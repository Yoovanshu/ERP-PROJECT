"""Doctoral programme rules: who sees a scholar, the research journey, progress reports with
supervisor sign-off, report cycles for everyone at once, and public vivas and seminars.

Who does what (docs/security/permission-matrix.md): the PhD coordinator schedules and completes milestones and opens report cycles
(not office staff in general); a scholar's supervisors and the PhD coordinator sign off progress reports; office staff and the Dean
read status only; the award of a degree is two people (see awards.py). Only roles that hold today count.

Events: "phd.report_submitted" (milestone_id), "phd.report_signed_off" (milestone_id),
"phd.milestone_scheduled" (milestone_id, is_public, title, summary, when, venue): the Notices module
turns public ones into a notice on the website.
"""
import datetime

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone

from core import audit, events, roles
from core.models import StoredFile
from core.notify import notify
from core.permissions import is_office
from core.templatetags.core_tags import fulldate

from .models import Milestone, PhDScholar, Supervision

COORDINATORS = ("phd_coordinator",)
REMIND_DAYS = 14  # scholars are reminded this many days before a report is due
# The stages every scholar passes through, in order. DRC and RAC meetings are listed with the milestones, not here.
JOURNEY = ["coursework", "proposal", "progress_report", "pre_submission", "thesis_submission", "viva"]


class PhDProblem(Exception):
    """A readable reason a doctoral action cannot go ahead."""


class NotAllowed(PermissionDenied, PhDProblem):
    """The person's role does not allow this. A page shows it as 403; code may catch it as PermissionDenied or as PhDProblem."""


# --- who sees what -------------------------------------------------------------------------------

def scholar_for(user):
    student = getattr(user, "student", None)
    return getattr(student, "phd", None) if student is not None else None


def is_coordinator(user):
    """True for a PhD coordinator (the role, today). Office staff and the Dean are not: they read status only."""
    return bool(user and user.is_authenticated and user.has_role(*COORDINATORS))


def require_coordinator(user):
    """Raise NotAllowed unless the person is a PhD coordinator."""
    if not is_coordinator(user):
        raise NotAllowed("Only the PhD coordinator does this.")


def can_see_all(user):
    """May this person list every scholar (status, stage, next milestone)? The PhD coordinator, office staff and the Dean."""
    return bool(user and user.is_authenticated and (user.has_role(*COORDINATORS) or is_office(user)))


def supervised_by(user):
    faculty = getattr(user, "faculty", None)
    if faculty is None:
        return PhDScholar.objects.none()
    return PhDScholar.objects.filter(supervisions__faculty=faculty).distinct()


def is_supervisor(user, scholar):
    faculty = getattr(user, "faculty", None)
    return faculty is not None and scholar.supervisions.filter(faculty=faculty).exists()


def can_view(user, scholar):
    """May this person read the scholar's reports and notes? The scholar, a supervisor who holds the faculty role today, or the PhD
    coordinator (the file rule for progress reports asks this). Office staff and the Dean see status only: see `can_see_status`."""
    if not (user and user.is_authenticated):
        return False
    if scholar.student.user_id == user.id or is_coordinator(user):
        return True
    return user.has_role("faculty") and is_supervisor(user, scholar)


def can_see_status(user, scholar):
    """May this person open the scholar's page (stage, milestones, dates)? Everyone in `can_view`, and office staff and the Dean."""
    return can_view(user, scholar) or bool(user and user.is_authenticated and is_office(user))


def coordinators():
    """People who hold the PhD coordinator role today."""
    return roles.holders(*COORDINATORS)


def supervisor_users(scholar):
    return [s.faculty.user for s in scholar.supervisions.select_related("faculty__user") if s.faculty_id and s.faculty.user_id]


# --- the journey ---------------------------------------------------------------------------------

def journey(scholar):
    """One row per stage of the PhD, top to bottom: done, current or ahead, with the milestone behind it."""
    rows = {}
    for m in scholar.milestones.all():
        rows.setdefault(m.kind, []).append(m)
    result, current_found = [], False
    for kind in JOURNEY:
        items = rows.get(kind, [])
        label = dict(Milestone.KINDS)[kind]
        if kind == "progress_report":
            done = [m for m in items if m.is_done]
            open_items = [m for m in items if not m.is_done]
            if open_items:
                state = "current" if not current_found else "todo"
            else:
                state = "done" if done else "todo"
            meta = f"{len(done)} of {len(items)} signed off" if items else "Every six months once research starts"
            focus = open_items[0] if open_items else (done[-1] if done else None)
        else:
            focus = items[-1] if items else None
            state = "done" if focus and focus.is_done else ("current" if focus and not current_found else "todo")
            meta = _meta(focus)
        if state == "current":
            current_found = True
        result.append({"kind": kind, "label": label, "state": state, "meta": meta, "milestone": focus, "icon": Milestone.ICONS[kind]})
    if not current_found:  # nothing scheduled yet: the first stage not done is where the scholar is
        for row in result:
            if row["state"] == "todo":
                row["state"] = "current"
                break
    return result


def _meta(milestone):
    if milestone is None:
        return "Not scheduled yet"
    if milestone.is_done:
        return f"{milestone.get_status_display()}, {fulldate(milestone.signed_off_at or milestone.scheduled_at or milestone.due_on)}"
    if milestone.scheduled_at:
        venue = f", {milestone.venue_name}" if milestone.venue_name else ""
        return f"{fulldate(milestone.scheduled_at)}{venue}"
    if milestone.due_on:
        return f"Due {fulldate(milestone.due_on)}"
    return milestone.get_status_display()


def next_milestone(scholar):
    """The next thing the scholar has to do or attend (reports already with the supervisor do not count)."""
    return scholar.milestones.exclude(status__in=("completed", "waived", "submitted")).order_by("due_on", "scheduled_at").first()


# --- progress reports ------------------------------------------------------------------------------

@transaction.atomic
def submit_report(milestone, user, upload, summary=""):
    """The scholar uploads a report (PDF). Supervisors are asked to sign it off. Publishes "phd.report_submitted"."""
    scholar = milestone.scholar
    if scholar.student.user_id != user.id:
        raise PhDProblem("Only the scholar can submit their own report.")
    if milestone.status in ("completed", "waived"):
        raise PhDProblem("This one is already complete.")
    if upload is None:
        raise PhDProblem("Attach the report as a PDF.")
    milestone.document = StoredFile.from_upload(upload, owner=user, restricted=True)
    milestone.status, milestone.submitted_at, milestone.supervisor_signed_off = "submitted", timezone.now(), False
    if summary.strip():
        milestone.notes = summary.strip()
    milestone.save(update_fields=["document", "status", "submitted_at", "supervisor_signed_off", "notes", "updated_at"])
    audit.log("update", milestone, summary=f"{milestone.label} submitted by {scholar}", actor=user)
    notify(supervisor_users(scholar), f"{scholar.student.full_name} submitted a {milestone.label.lower()}", "Read it and sign it off.",
           link=reverse("phd:scholar", args=[scholar.pk]), kind="phd")
    events.publish("phd.report_submitted", milestone_id=str(milestone.id))
    return milestone


@transaction.atomic
def sign_off(milestone, user, note=""):
    """A supervisor accepts the report. The scholar and the PhD coordinator are told."""
    scholar = milestone.scholar
    if not (is_supervisor(user, scholar) or is_coordinator(user)):
        raise NotAllowed("Only a supervisor or the PhD coordinator can sign this off.")
    if milestone.status != "submitted":
        raise PhDProblem("There is nothing submitted to sign off yet.")
    milestone.supervisor_signed_off, milestone.signed_off_at, milestone.status = True, timezone.now(), "completed"
    if note.strip():
        milestone.notes = (milestone.notes + "\n\n" if milestone.notes else "") + f"Supervisor: {note.strip()}"
    milestone.save(update_fields=["supervisor_signed_off", "signed_off_at", "status", "notes", "updated_at"])
    audit.log("approve", milestone, summary=f"{milestone.label} of {scholar} signed off", actor=user)
    notify([scholar.student.user], f"{milestone.label} signed off", note[:140] or "Your supervisor accepted it.", link=reverse("phd:mine"), kind="phd")
    notify(coordinators(), f"{milestone.label} of {scholar.student.full_name} signed off", "", link=reverse("phd:scholar", args=[scholar.pk]), kind="phd")
    events.publish("phd.report_signed_off", milestone_id=str(milestone.id))
    return milestone


def send_back(milestone, user, note):
    """A supervisor asks for changes: the report goes back to the scholar."""
    if not (is_supervisor(user, milestone.scholar) or is_coordinator(user)):
        raise NotAllowed("Only a supervisor or the PhD coordinator can send this back.")
    if not note.strip():
        raise PhDProblem("Tell the scholar what to change.")
    milestone.status = "upcoming"
    milestone.notes = (milestone.notes + "\n\n" if milestone.notes else "") + f"Supervisor asked for changes: {note.strip()}"
    milestone.save(update_fields=["status", "notes", "updated_at"])
    notify([milestone.scholar.student.user], f"{milestone.label}: changes asked", note[:140], link=reverse("phd:mine"), kind="phd")
    audit.log("update", milestone, summary=f"{milestone.label} of {milestone.scholar} sent back", actor=user)


@transaction.atomic
def open_report_cycle(due_on, user, title=""):
    """One six-monthly progress report for every scholar in the research stage, due on the same day.
    Scholars who already have one due that day are skipped. Returns the number created. The PhD coordinator only (`user`)."""
    if user is not None:
        require_coordinator(user)
    if due_on <= timezone.localdate():
        raise PhDProblem("Choose a date in the future.")
    title = title.strip() or f"Progress report due {due_on:%B %Y}"
    made = 0
    for scholar in PhDScholar.objects.filter(stage="research").select_related("student__user"):
        _, created = Milestone.objects.get_or_create(scholar=scholar, kind="progress_report", due_on=due_on, defaults={"title": title})
        if created:
            made += 1
            notify([scholar.student.user], title, f"Upload it in My research by {fulldate(due_on)}.", link=reverse("phd:mine"), kind="phd")
    audit.log("create", summary=f"Report cycle for {fulldate(due_on)}: {made} scholars", actor=user)
    return made


def remind_due_reports():
    """Scheduled job: remind scholars once, two weeks before a report is due."""
    today = timezone.localdate()
    rows = Milestone.objects.filter(kind="progress_report", status="upcoming", reminded_at__isnull=True,
                                    due_on__gte=today, due_on__lte=today + datetime.timedelta(days=REMIND_DAYS)).select_related("scholar__student__user")
    count = 0
    for m in rows:
        notify([m.scholar.student.user], f"{m.label} is due {fulldate(m.due_on)}", "Upload it in My research.", link=reverse("phd:mine"), kind="phd")
        m.reminded_at = timezone.now()
        m.save(update_fields=["reminded_at", "updated_at"])
        count += 1
    return count


# --- seminars and vivas ----------------------------------------------------------------------------

@transaction.atomic
def schedule(scholar, kind, when, venue, user, title="", is_public=None):
    """Schedule a meeting, seminar or viva. The PhD coordinator only (`user`; a seed or job passes None).

    Pre-submission seminars are public by default: they appear on the website, and the Notices module posts a notice. A viva is
    never public when it is scheduled: it becomes public (listed, with a notice) only after the Dean approves the award, whatever
    `is_public` says. Publishes "phd.milestone_scheduled".
    """
    if user is not None:
        require_coordinator(user)
    if kind not in dict(Milestone.KINDS):
        raise PhDProblem("Unknown kind of milestone.")
    if when <= timezone.now():
        raise PhDProblem("Choose a date and time in the future.")
    is_public = kind in Milestone.PUBLIC_KINDS if is_public is None else is_public
    if kind in Milestone.PUBLIC_AFTER_AWARD:
        is_public = False
    milestone = scholar.milestones.filter(kind=kind, status__in=("upcoming", "scheduled")).first() or Milestone(scholar=scholar, kind=kind)
    milestone.title, milestone.scheduled_at, milestone.venue_name = title.strip(), when, venue.strip()
    milestone.status, milestone.is_public = "scheduled", is_public
    milestone.due_on = timezone.localtime(when).date()
    milestone.save()
    audit.log("update", milestone, summary=f"{milestone.label} of {scholar} scheduled for {fulldate(when)}", actor=user)
    notify([scholar.student.user], f"{milestone.label} scheduled", f"{fulldate(when)}, {venue}", link=reverse("phd:mine"), kind="phd")
    notify(supervisor_users(scholar), f"{milestone.label} scheduled: {scholar.student.full_name}", f"{fulldate(when)}, {venue}",
           link=reverse("phd:scholar", args=[scholar.pk]), kind="phd")  # the scholar's page opens for a supervisor; "My research" is the scholar's own
    supervisors = ", ".join(s.faculty.display_name if s.faculty_id else s.external_name for s in scholar.supervisions.all())
    events.publish("phd.milestone_scheduled", milestone_id=str(milestone.id), is_public=is_public,
                   title=f"{milestone.get_kind_display()}: {scholar.student.full_name}",
                   summary=f"“{scholar.tentative_title}”. Supervised by {supervisors}." if scholar.tentative_title else f"Supervised by {supervisors}.",
                   when=when.isoformat(), venue=venue.strip(), demo=scholar.is_demo)
    return milestone


def complete(milestone, user, outcome=""):
    """Record that a seminar, meeting or other milestone took place. The PhD coordinator only.

    A viva does not complete the degree here: it is recorded as held and waits for the Dean (`awards.record_viva`), and never for a
    scholar the coordinator supervises. Submitting the thesis moves the stage to "submitted", an approved proposal to "research".
    """
    require_coordinator(user)
    if milestone.kind == "viva":
        from . import awards

        awards.record_viva(milestone, user, outcome)
        return milestone
    milestone.status = "completed"
    milestone.signed_off_at = timezone.now()
    if outcome.strip():
        milestone.notes = (milestone.notes + "\n\n" if milestone.notes else "") + outcome.strip()
    milestone.save(update_fields=["status", "signed_off_at", "notes", "updated_at"])
    scholar = milestone.scholar
    before = {"stage": scholar.stage}
    new_stage = {"thesis_submission": "submitted", "proposal": "research"}.get(milestone.kind)
    if new_stage:
        scholar.stage = new_stage
        scholar.save(update_fields=["stage", "updated_at"])
    audit.log("update", milestone, summary=f"{milestone.label} of {scholar} held", actor=user,
              changes={"before": {**before, "status": "scheduled"}, "after": {"stage": scholar.stage, "status": "completed"}})
    return milestone


# --- numbers -------------------------------------------------------------------------------------

def office_stats():
    today = timezone.localdate()
    scholars = PhDScholar.objects.all()
    by_stage = dict(scholars.values_list("stage").annotate(n=Count("id")))
    reports = Milestone.objects.filter(kind="progress_report")
    return {
        "scholars": scholars.exclude(stage="awarded").count(),
        "by_stage": [(key, label, by_stage.get(key, 0)) for key, label in PhDScholar.STAGES],
        "to_sign": reports.filter(status="submitted").count(),
        "overdue": reports.filter(status="upcoming", due_on__lt=today).count(),
        "due_soon": reports.filter(status="upcoming", due_on__gte=today, due_on__lte=today + datetime.timedelta(days=30)).count(),
        "public_upcoming": Milestone.objects.filter(is_public=True, status="scheduled", scheduled_at__gte=timezone.now()).count(),
        "fellows": scholars.filter(~Q(fellowship="none")).exclude(stage="awarded").count(),
    }


def supervisors_load():
    """Scholars per supervisor (department faculty), most first."""
    rows = (Supervision.objects.filter(faculty__isnull=False).exclude(scholar__stage="awarded").values("faculty__title", "faculty__full_name")
            .annotate(n=Count("scholar", distinct=True)).order_by("-n", "faculty__full_name"))
    return [{"label": f"{r['faculty__title']} {r['faculty__full_name']}", "value": r["n"], "tone": "lilac"} for r in rows]
