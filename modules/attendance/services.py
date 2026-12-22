"""Attendance rules: the policy, class codes for self check-in, per-subject standing (can miss N, need N) and leave that marks
sessions on duty or medical. Registers (marking, the edit window, reopening) are in `registers.py`; who may do what is in `rules.py`.

Events: "leave.requested" (leave_id), "leave.approved" (leave_id). "attendance.marked" is published by `registers.save_register`.
"""
import datetime
import math
import secrets

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Min, Q
from django.urls import reverse
from django.utils import timezone

from core import approvals, audit, events, ratelimit
from core.models import StoredFile
from core.notify import notify
from core.refs import next_ref
from modules.academics import access
from modules.academics.models import current_assignment_q
from modules.timetable.models import ClassSession

from . import rules
from .models import AttendanceCode, AttendancePolicy, AttendanceRecord, LeaveRequest

PRESENT = AttendanceRecord.COUNTS_AS_PRESENT
MARKABLE = {"present", "absent", "late"}
LOCKED_BY_LEAVE = {"on_duty", "medical"}
CODE_SECONDS = 60
CODE_BEFORE_MINUTES = 15  # a class code can be shown this long before the class starts (the register opens at the same time)
CODE_AFTER_MINUTES = 30  # and this long after it ends, for the student who comes in late
CODE_STATUSES = {"scheduled", "conducted", "extra"}  # a cancelled or moved class has no code


class AttendanceProblem(Exception):
    """A readable reason an attendance action cannot go ahead."""


# --- policy ------------------------------------------------------------------------------

def policy_for(programme=None):
    """The programme's policy, else the default row, else the settings default."""
    row = AttendancePolicy.objects.filter(programme=programme).first() if programme else None
    row = row or AttendancePolicy.objects.filter(programme__isnull=True).first()
    return row or AttendancePolicy(min_percent=settings.FCB.get("ATTENDANCE_MIN_PERCENT", 75), edit_window_hours=72)


def standing(attended, held, min_percent):
    """{"pct", "can_miss", "need", "state"}: how many classes a student can miss in a row and stay at the
    minimum, or how many they must attend in a row to get back to it."""
    if not held:
        return {"pct": None, "can_miss": None, "need": None, "state": "none", "tone": "ink"}
    share, m = attended / held, min_percent / 100
    pct = math.floor(share * 100)  # never round up across the line: 74.6% shows as 74%
    if share >= m:
        can_miss = math.floor(attended / m - held + 1e-9)
        state = "close" if can_miss <= 1 else "good"
        return {"pct": pct, "can_miss": can_miss, "need": 0, "state": state, "tone": "marigold" if state == "close" else "neem"}
    need = math.ceil((m * held - attended) / (1 - m) - 1e-9) if m < 1 else None
    return {"pct": pct, "can_miss": 0, "need": need, "state": "short", "tone": "alert"}


# --- class codes (students check themselves in) --------------------------------------------

def code_problem(session, now=None):
    """None when a class code may be shown and used for this class now; otherwise the reason, in plain words.

    A code only exists around the class: from `CODE_BEFORE_MINUTES` before it starts to `CODE_AFTER_MINUTES` after it ends, and never after
    the teachers' edit window (or a reopening) has closed, so a code cannot change an old register that only the coordinator may reopen.
    A cancelled or moved class has none."""
    from . import registers  # registers.py imports this file

    now = now or timezone.now()
    if session.status not in CODE_STATUSES:
        return "This class was cancelled or moved, so it has no class code."
    if now < session.starts_at - datetime.timedelta(minutes=CODE_BEFORE_MINUTES):
        return f"The class code is ready {CODE_BEFORE_MINUTES} minutes before the class starts."
    if now > session.ends_at + datetime.timedelta(minutes=CODE_AFTER_MINUTES) or now > registers.editable_until(session):
        return "This class is over, so its code is closed. To correct its register, ask the programme coordinator to reopen it."
    return None


def issue_code(session, user):
    """A fresh four-digit code for this class, valid for CODE_SECONDS. Shown on the projector.

    Only a teacher of the class (PermissionDenied otherwise), and only around the class time (AttendanceProblem with the reason: `code_problem`)."""
    if not rules.teaches(user, session):
        raise PermissionDenied("Only the teacher of this class can show its code.")
    problem = code_problem(session)
    if problem:
        raise AttendanceProblem(problem)
    code = f"{secrets.randbelow(9000) + 1000}"
    return AttendanceCode.objects.create(session=session, code=code, created_by=user,
                                         expires_at=timezone.now() + datetime.timedelta(seconds=CODE_SECONDS))


def check_in(student, code):
    """Mark the student present in the class whose live code matches. Five wrong tries lock for ten minutes (`check_in` in FCB_RATE_LIMITS,
    counted atomically in `core.ratelimit`, so five requests at the same moment cannot all get a guess).

    A code counts only while its class is on (`code_problem`): a code for a class that is over, or not yet near, is a wrong code."""
    if ratelimit.locked_for("check_in", student.pk):
        raise AttendanceProblem("Too many wrong codes. Wait ten minutes, or tell your teacher.")
    live = AttendanceCode.objects.filter(code=code.strip(), expires_at__gte=timezone.now()).select_related("session__group__offering__programme")
    for item in live:
        if code_problem(item.session) is None and student.pk in item.session.group.student_ids():
            old = AttendanceRecord.objects.filter(session=item.session, student=student).first()
            if old and old.method == "leave":
                return old  # approved leave stands; a code does not change it
            record, _ = AttendanceRecord.objects.update_or_create(
                session=item.session, student=student, defaults={"status": "present", "method": "qr", "marked_by": student.user})
            if old and old.status != "present":
                audit.log("update", item.session, actor=student.user, summary=f"{student} checked in with the class code after being marked {old.status}",
                          changes={"before": {str(student.pk): old.status}, "after": {str(student.pk): "present"}})
            return record
    ratelimit.fail("check_in", student.pk)
    raise AttendanceProblem("That code is not right, or it has changed. Look at the screen and try the new one.")


# --- standing --------------------------------------------------------------------------------

def _tally(records):
    """{group_id: (present, total)} from a record queryset."""
    rows = records.values("session__group").annotate(total=Count("id"), present=Count("id", filter=Q(status__in=PRESENT)))
    return {r["session__group"]: (r["present"], r["total"]) for r in rows}


def student_counts(student, groups):
    """{group id: (present, held)} for the student in each of the groups, from one grouped query."""
    return _tally(AttendanceRecord.objects.filter(student=student, session__group__in=groups))


def student_summary(student, groups):
    """One row per teaching group: counts, standing and the last absences."""
    policy = policy_for(student.programme)
    tally = _tally(AttendanceRecord.objects.filter(student=student, session__group__in=groups))
    absences = {}
    for record in (AttendanceRecord.objects.filter(student=student, session__group__in=groups, status="absent")
                   .select_related("session").order_by("-session__starts_at")):
        absences.setdefault(record.session.group_id, []).append(record.session)
    rows = []
    for group in groups:
        present, total = tally.get(group.pk, (0, 0))
        rows.append({"group": group, "present": present, "held": total, "absences": absences.get(group.pk, [])[:4],
                     **standing(present, total, policy.min_percent)})
    present = sum(r["present"] for r in rows)
    held = sum(r["held"] for r in rows)
    return {"rows": rows, "overall": standing(present, held, policy.min_percent), "min_percent": policy.min_percent,
            "present": present, "held": held}


def weekly_trend(student, weeks=8):
    """Attendance % per week for the last `weeks` weeks (None where nothing was held)."""
    today = timezone.localdate()
    start = today - datetime.timedelta(days=today.weekday() + 7 * (weeks - 1))
    buckets = [[0, 0] for _ in range(weeks)]
    for status, day in AttendanceRecord.objects.filter(student=student, session__date__gte=start).values_list("status", "session__date"):
        index = (day - start).days // 7
        if 0 <= index < weeks:
            buckets[index][1] += 1
            buckets[index][0] += status in PRESENT
    return [round(p * 100 / t) if t else None for p, t in buckets]


def group_report(group):
    """Per student: present, held, standing. Sorted with the lowest first."""
    policy = policy_for(group.offering.programme)
    rows = (AttendanceRecord.objects.filter(session__group=group).values("student")
            .annotate(total=Count("id"), present=Count("id", filter=Q(status__in=PRESENT))))
    counts = {r["student"]: (r["present"], r["total"]) for r in rows}
    report = []
    for student in group.students().select_related("programme", "section__batch"):
        present, total = counts.get(student.pk, (0, 0))
        report.append({"student": student, "present": present, "held": total, **standing(present, total, policy.min_percent)})
    report.sort(key=lambda r: (r["pct"] is None, r["pct"] if r["pct"] is not None else 0, r["student"].full_name))
    return report, policy.min_percent


def shortages(term, programme=None, batch=None):
    """(student, group, present, held, pct) for every subject where a student is below the minimum."""
    from modules.academics.models import TeachingGroup

    records = AttendanceRecord.objects.filter(session__group__offering__term=term)
    if programme:
        records = records.filter(student__programme=programme)
    if batch:
        records = records.filter(student__batch=batch)
    found = list(records.values("student", "session__group")
                 .annotate(total=Count("id"), present=Count("id", filter=Q(status__in=PRESENT))).filter(total__gte=4))
    from modules.people.models import Student

    policies = {p.programme_id: p for p in AttendancePolicy.objects.all()}  # every policy in one query: a programme's own, else the default (programme None)
    students = Student.objects.select_related("programme", "batch__programme", "section").in_bulk({r["student"] for r in found})
    groups = TeachingGroup.objects.select_related("offering__course", "offering__programme").in_bulk({r["session__group"] for r in found})
    out = []
    for row in found:
        student = students[row["student"]]
        policy = policies.get(student.programme_id) or policies.get(None)
        minimum = policy.min_percent if policy else settings.FCB.get("ATTENDANCE_MIN_PERCENT", 75)
        info = standing(row["present"], row["total"], minimum)
        if info["state"] == "short":
            out.append({"student": student, "group": groups[row["session__group"]], "present": row["present"], "held": row["total"], **info})
    out.sort(key=lambda r: (r["pct"], r["student"].full_name))
    return out


def unmarked_sessions(faculty=None, days=14):
    """Classes that have ended in the last `days` days with no register yet."""
    now = timezone.now()
    rows = ClassSession.objects.filter(ends_at__lt=now, ends_at__gte=now - datetime.timedelta(days=days),
                                       status__in=("scheduled", "conducted", "extra"), attendance__isnull=True)
    if faculty is not None:
        rows = rows.filter(current_assignment_q("group__assignments__"), group__assignments__faculty=faculty)
    return rows.select_related("group__offering__course", "venue").distinct().order_by("-starts_at")


def same_day_share(term):
    """Share of registers first saved on the day of the class (a success measure in the spec)."""
    firsts = (AttendanceRecord.objects.filter(session__group__offering__term=term, method="manual").values("session", "session__date")
              .annotate(first=Min("created_at")))
    total = same = 0
    for row in firsts:
        total += 1
        same += timezone.localtime(row["first"]).date() == row["session__date"]
    return round(same * 100 / total) if total else None


# --- leave -----------------------------------------------------------------------------------

@transaction.atomic
def submit_leave(student, kind, from_date, to_date, reason, upload=None, user=None):
    """Ask for duty or medical leave. Goes to the programme coordinator (approval chain "leave").
    Raises AttendanceProblem for a bad request, or when the "leave" chain is missing or has no steps (it never approves by itself).
    Publishes "leave.requested"."""
    if to_date < from_date:
        raise AttendanceProblem("The last day is before the first day.")
    if (to_date - from_date).days > 30:
        raise AttendanceProblem("One request can cover at most 31 days. Send another for the rest.")
    if from_date < timezone.localdate() - datetime.timedelta(days=30):
        raise AttendanceProblem("Leave must be asked for within 30 days.")
    leave = LeaveRequest(ref_no=next_ref("LV"), student=student, kind=kind, from_date=from_date, to_date=to_date, reason=reason.strip())
    if upload:
        leave.evidence = StoredFile.from_upload(upload, owner=user)
    try:
        approvals.start(leave, policy_key="leave")
    except approvals.NoApprovalChain as exc:
        raise AttendanceProblem(str(exc)) from exc
    leave.save()
    audit.log("create", leave, summary=f"Leave requested: {leave}", actor=user)
    events.publish("leave.requested", leave_id=str(leave.id))
    notify(approvals.approvers_for_current_step(leave), f"Leave request: {student.full_name}",
           f"{leave.get_kind_display()}, {from_date:%d %b} to {to_date:%d %b}", link=reverse("attendance:leave_approvals"), kind="attendance")
    return leave


@transaction.atomic
def apply_leave(leave, actor):
    """Approved: every class of the student's groups in the date range becomes on duty or medical."""
    from modules.academics.selectors import groups_for_student

    leave.status = "approved"
    leave.decided_at = timezone.now()
    leave.save(update_fields=["status", "decided_at", "updated_at"])
    sessions = ClassSession.objects.filter(group__in=groups_for_student(leave.student), date__gte=leave.from_date, date__lte=leave.to_date,
                                           status__in=("scheduled", "conducted", "extra"))
    marked, before, after = 0, {}, {}
    for session in sessions:
        old = AttendanceRecord.objects.filter(session=session, student=leave.student).first()
        if old is not None and old.status != leave.kind:
            before[str(session.pk)], after[str(session.pk)] = old.status, leave.kind
        AttendanceRecord.objects.update_or_create(session=session, student=leave.student,
                                                  defaults={"status": leave.kind, "method": "leave", "marked_by": actor, "note": leave.ref_no})
        marked += 1
    if before:  # registers that were already saved changed because of the leave: the old and new status of each class is kept
        audit.log("update", leave, actor=actor, summary=f"Leave {leave.ref_no} changed {len(before)} saved registers for {leave.student}",
                  changes={"before": before, "after": after})
    if leave.student.user_id:
        notify([leave.student.user], f"Leave approved: {leave.ref_no}", f"{marked} classes marked {leave.get_kind_display().split(' (')[0].lower()}.",
               link=reverse("attendance:leave"), kind="attendance")
    events.publish("leave.approved", leave_id=str(leave.id))
    return marked


def close_leave(leave, status, actor, comment=""):
    leave.status = status
    leave.decided_at = timezone.now()
    leave.save(update_fields=["status", "decided_at", "updated_at"])
    if leave.student.user_id:
        words = {"rejected": "not approved", "returned": "sent back to you"}
        notify([leave.student.user], f"Leave {words.get(status, status)}: {leave.ref_no}", comment, link=reverse("attendance:leave"), kind="attendance")


def cancel_leave(leave, user):
    if leave.student.user_id != user.id or leave.status not in ("pending", "returned"):
        raise AttendanceProblem("This request can no longer be cancelled.")
    leave.status = "cancelled"
    leave.save(update_fields=["status", "updated_at"])
    audit.log("update", leave, summary=f"Leave request cancelled: {leave}", actor=user, changes={"before": {"status": "pending"}, "after": {"status": "cancelled"}})


def leave_queue(user):
    """What the leave page shows this person: (to decide, to watch, recently decided).

    "To decide" are the pending requests the person can act on (the programme coordinator of the student's programme). "To watch" are
    the other pending requests, only for office staff and the Dean, who read every programme. "Recently decided" are the last eight
    decided requests: every programme for office staff and the Dean, only the coordinator's own programmes for a coordinator.
    """
    from core.permissions import is_office

    pending = list(LeaveRequest.objects.filter(status="pending").select_related("student__programme", "student__batch__programme", "evidence"))
    mine = [x for x in pending if approvals.can_act(user, x)]
    decided = LeaveRequest.objects.exclude(status="pending").select_related("student__programme").order_by("-decided_at")
    if not is_office(user):
        decided = decided.filter(student__programme_id__in=access.coordinator_programmes(user))
    watching = [x for x in pending if x not in mine] if is_office(user) else []
    return mine, watching, list(decided[:8])


def remind_unmarked():
    """Scheduled job (evening): tell each teacher once a day about today's classes without a register."""
    today = timezone.localdate()
    key = f"attendance-remind:{today.isoformat()}"
    if timezone.localtime().hour < 18 or cache.get(key):
        return 0
    cache.set(key, True, 60 * 60 * 20)
    told = 0
    from modules.people.models import Faculty

    for faculty in Faculty.objects.filter(current_assignment_q("assignments__"), user__isnull=False, user__is_active=True, assignments__isnull=False).distinct():
        rows = [s for s in unmarked_sessions(faculty, days=1) if s.date == today]
        if rows:
            notify([faculty.user], f"{len(rows)} register{'s' if len(rows) != 1 else ''} to mark today", ", ".join(str(s.group) for s in rows),
                   link=reverse("attendance:faculty"), kind="attendance")
            told += 1
    return told
