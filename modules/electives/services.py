"""Elective rules: who ranks what, saving preferences, allocation by the window's rule, publishing
(which creates enrolments and group memberships), and the M.Com PG Diploma credit check.

Events: "electives.published" (window_id).
"""
from collections import Counter, defaultdict

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import audit, events, roles
from core.notify import notify
from modules.academics.models import Enrollment, GroupMembership, TeachingGroup
from modules.people.models import Student

from . import rules
from .models import ElectiveAllocation, ElectivePreference, ElectiveWindow

DIPLOMA_CREDITS = 8  # M.Com (PGCF): a PG Diploma exit after two semesters needs 8 credits in one specialisation


class ElectiveProblem(Exception):
    """A readable reason an elective action cannot go ahead."""


def require_manager(user, window):
    """Refuse (PermissionDenied) anyone who may not run this window: only office staff and the coordinator of its programme may.
    `user=None` means a seed or a server command and is not checked."""
    if user is not None and not rules.can_manage(user, window):
        raise PermissionDenied("This elective window belongs to another programme.")


# --- who and what ---------------------------------------------------------------------------

def students_for(window):
    return Student.objects.filter(status="active", batch__in=window.batches.all()).select_related("programme", "batch", "section")


def windows_for(student):
    return (ElectiveWindow.objects.filter(batches=student.batch_id).exclude(status="draft")
            .prefetch_related("options__offering__course").order_by("-opens_at"))


def is_open(window):
    now = timezone.now()
    return window.status == "open" and window.opens_at <= now <= window.closes_at


def options_for(window, student):
    """Options this student may choose (an option can be limited to some programmes)."""
    rows = []
    for option in window.options.select_related("offering__course", "offering__course__specialisation"):
        allowed = (option.eligibility or {}).get("programmes")
        if not allowed or student.programme.code in allowed:
            rows.append(option)
    return rows


def demand(window):
    """{option_id: {"first": n, "any": n}} from submitted rankings."""
    first, anywhere = Counter(), Counter()
    for rankings in window.preferences.filter(submitted_at__isnull=False).values_list("rankings", flat=True):
        if rankings:
            first[rankings[0]] += 1
        anywhere.update(rankings)
    return {str(o.pk): {"first": first[str(o.pk)], "any": anywhere[str(o.pk)]} for o in window.options.all()}


# --- preferences ---------------------------------------------------------------------------------

@transaction.atomic
def save_preferences(window, student, ranked_ids, user=None):
    """Store the student's ranking (first choice first). Raises ElectiveProblem if the window is closed,
    the student is not eligible, or the number of choices is outside the window's limits."""
    if not is_open(window):
        raise ElectiveProblem("This window is not open for preferences.")
    if not students_for(window).filter(pk=student.pk).exists():
        raise ElectiveProblem("This elective window is for another batch.")
    allowed = {str(o.pk) for o in options_for(window, student)}
    ranked = []
    for option_id in ranked_ids:
        if option_id in allowed and option_id not in ranked:
            ranked.append(option_id)
    if not window.min_choices <= len(ranked) <= window.max_choices:
        raise ElectiveProblem(f"Rank between {window.min_choices} and {window.max_choices} options.")
    pref, _ = ElectivePreference.objects.update_or_create(window=window, student=student,
                                                          defaults={"rankings": ranked, "submitted_at": timezone.now()})
    audit.log("update", pref, summary=f"Elective preferences saved for {window}", actor=user)
    return pref


# --- allocation ------------------------------------------------------------------------------------

@transaction.atomic
def allocate(window, user=None):
    """Replace any automatic allocation with a fresh one. Students are served in rounds by choice
    (everyone's first choice, then second...); when an option is full, earlier submissions win.
    Students who did not rank are placed in the options with the most room. Manual moves are kept.
    Returns {"placed": n, "first_choice": n, "unranked": n}. Only office staff and the coordinator of the window's programme may run it
    (PermissionDenied otherwise)."""
    require_manager(user, window)
    if window.status in ("draft", "open") and timezone.now() < window.closes_at:
        raise ElectiveProblem("Close the window before allocating.")
    window.allocations.filter(method="auto").delete()
    options = {str(o.pk): o for o in window.options.all()}
    taken = Counter(str(a.option_id) for a in window.allocations.all())
    have = defaultdict(set)
    for a in window.allocations.all():
        have[a.student_id].add(str(a.option_id))
    prefs = list(window.preferences.filter(submitted_at__isnull=False).select_related("student").order_by("submitted_at"))
    placed, first_choice, made = 0, 0, []
    for round_no in range(max((len(p.rankings) for p in prefs), default=0)):
        for pref in prefs:
            if len(have[pref.student_id]) >= window.picks or round_no >= len(pref.rankings):
                continue
            option_id = pref.rankings[round_no]
            option = options.get(option_id)
            if option is None or option_id in have[pref.student_id] or taken[option_id] >= option.capacity:
                continue
            taken[option_id] += 1
            have[pref.student_id].add(option_id)
            made.append(ElectiveAllocation(window=window, student=pref.student, option=option, method="auto", rank_given=round_no + 1))
            placed += 1
            first_choice += round_no == 0
    unranked = 0
    ranked_ids = {p.student_id for p in prefs}
    for student in students_for(window).order_by("full_name"):
        while len(have[student.pk]) < window.picks:
            room = sorted((o for oid, o in options.items() if oid not in have[student.pk] and taken[oid] < o.capacity),
                          key=lambda o: taken[str(o.pk)] - o.capacity)
            if not room:
                break
            option = room[0]
            taken[str(option.pk)] += 1
            have[student.pk].add(str(option.pk))
            made.append(ElectiveAllocation(window=window, student=student, option=option, method="auto", rank_given=None))
            placed += 1
            unranked += student.pk not in ranked_ids
    ElectiveAllocation.objects.bulk_create(made)
    window.status = "allocated"
    window.save(update_fields=["status", "updated_at"])
    audit.log("update", window, summary=f"Allocated {placed} places in {window}", actor=user)
    return {"placed": placed, "first_choice": first_choice, "unranked": unranked}


def move(allocation, option, user=None):
    """Coordinator override: put this student in another option (capacity is not enforced). Only office staff and the coordinator of the
    window's programme may (PermissionDenied otherwise). The audit log keeps the old and the new option."""
    require_manager(user, allocation.window)
    if allocation.window.status == "published":
        raise ElectiveProblem("Results are published; change the teaching group instead.")
    if ElectiveAllocation.objects.filter(window=allocation.window, student=allocation.student, option=option).exists():
        raise ElectiveProblem(f"{allocation.student.full_name} already has that elective.")
    before = {"option": str(allocation.option), "method": allocation.method}
    allocation.option = option
    allocation.method = "manual"
    allocation.save(update_fields=["option", "method", "updated_at"])
    audit.log("update", allocation, summary=f"Moved {allocation.student} to {option}", actor=user,
              changes={"before": before, "after": {"option": str(option), "method": "manual"}})
    return allocation


def group_for(option, window):
    """The teaching group students join; created for the option if it has none yet."""
    if option.group_id:
        return option.group
    group = TeachingGroup.objects.create(offering=option.offering, label=window.title[:60], capacity=option.capacity)
    option.group = group
    option.save(update_fields=["group", "updated_at"])
    return group


@transaction.atomic
def publish(window, user=None):
    """Make allocations real: enrolments and group memberships, then tell every student. Only office staff and the coordinator of the
    window's programme may (PermissionDenied otherwise). Publishes "electives.published"."""
    require_manager(user, window)
    if window.status != "allocated":
        raise ElectiveProblem("Run the allocation first.")
    rows = list(window.allocations.select_related("option__offering", "student__user"))
    groups = {}  # one teaching group per option, created once
    for a in rows:
        if a.option_id not in groups:
            groups[a.option_id] = group_for(a.option, window)
        Enrollment.objects.update_or_create(student=a.student, offering=a.option.offering, defaults={"source": "elective", "status": "active"})
        GroupMembership.objects.get_or_create(group=groups[a.option_id], student=a.student)
    window.status = "published"
    window.save(update_fields=["status", "updated_at"])
    by_student = defaultdict(list)
    for a in rows:
        by_student[a.student].append(a.option.offering.course.title)
    for student, titles in by_student.items():
        if student.user_id:
            notify([student.user], f"Your electives: {window.title}", ", ".join(titles), link=reverse("electives:mine"), kind="electives")
    audit.log("publish", window, summary=f"Elective results published for {window} ({len(rows)} places)", actor=user)
    events.publish("electives.published", window_id=str(window.id))
    return len(rows)


# --- the M.Com PG Diploma rule --------------------------------------------------------------------

def diploma_progress(student):
    """Credits per specialisation from discipline electives the student is enrolled in.
    Returns {"rows": [(name, credits)], "qualifies": name or None, "best": (name, credits)}."""
    credits = Counter()
    for enrollment in (Enrollment.objects.filter(student=student, status="active", offering__course__course_type="dse")
                       .select_related("offering__course__specialisation")):
        spec = enrollment.offering.course.specialisation
        if spec and spec.name != "General":
            credits[spec.name] += float(enrollment.offering.course.credits or 0)
    rows = credits.most_common()
    best = rows[0] if rows else None
    return {"rows": rows, "best": best, "needed": DIPLOMA_CREDITS,
            "qualifies": best[0] if best and best[1] >= DIPLOMA_CREDITS else None}


def office_users():
    """The office staff who hold the role today and whose account is on (a role that has ended is not included)."""
    return roles.holders("office_staff")
