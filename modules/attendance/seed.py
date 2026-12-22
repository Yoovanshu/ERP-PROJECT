"""Default attendance policy (reference) and demo registers for every class held so far this term.

Each demo student has a steady habit (most attend 80 to 95 percent, a few much less), so the
shortage lists and the "can miss" numbers look like a real term. Two of Dr. Meera Iyer's recent
classes are left unmarked so her dashboard shows the reminder.
"""
import contextlib
import datetime
import random

from django.conf import settings
from django.utils import timezone

from core import approvals

from . import services
from .models import AttendancePolicy, AttendanceRecord, LeaveRequest


def seed_reference():
    if AttendancePolicy.objects.filter(programme__isnull=True).exists():
        return None
    AttendancePolicy.objects.create(min_percent=settings.FCB.get("ATTENDANCE_MIN_PERCENT", 75), edit_window_hours=72)
    return "Default attendance policy (75%, 72 hours)"


@contextlib.contextmanager
def _keep_given_times():
    """Let bulk_create store the timestamps we give (registers saved after each class, not all now)."""
    fields = [AttendanceRecord._meta.get_field(name) for name in ("created_at", "updated_at", "marked_at")]
    saved = [(f.auto_now, f.auto_now_add) for f in fields]
    for f in fields:
        f.auto_now = f.auto_now_add = False
    try:
        yield
    finally:
        for f, (now, add) in zip(fields, saved):
            f.auto_now, f.auto_now_add = now, add


def _last(weekday, before):
    """The most recent given weekday (1 = Monday) strictly before `before`."""
    back = (before.isoweekday() - weekday) % 7 or 7
    return before - datetime.timedelta(days=back)


def seed_demo(ctx):
    seed_reference()
    if AttendanceRecord.objects.exists():
        return "Registers already present"
    from modules.academics.models import Term
    from modules.timetable.models import ClassSession

    rng = random.Random(75)
    now, today = timezone.now(), timezone.localdate()
    term = ctx.get("term") or Term.current()
    students = ctx.get("students", [])
    aarav = ctx["persona_students"]["student"]
    meera = ctx["persona_faculty"]["faculty"]
    arjun = ctx["persona_faculty"]["coordinator"]
    habit = {s.pk: min(0.99, max(0.8, rng.gauss(0.92, 0.035))) for s in students}
    for s in rng.sample(students, 7):
        habit[s.pk] = rng.uniform(0.58, 0.72)  # a few who will show up on shortage lists
    habit[aarav.pk] = 0.93
    sessions = list(ClassSession.objects.filter(group__offering__term=term, ends_at__lt=now, status__in=("scheduled", "conducted", "extra"))
                    .prefetch_related("faculty__user").order_by("starts_at"))
    recent_meera = [s for s in sessions if s.date >= today - datetime.timedelta(days=4) and meera in s.faculty.all()]
    skip = {s.pk for s in recent_meera[-2:]}  # two recent classes left for Dr. Iyer to mark
    from modules.academics.selectors import groups_for_student

    aarav_groups = sorted((g.pk for g in groups_for_student(aarav, term)), key=str)
    weak = aarav_groups[1] if len(aarav_groups) > 1 else None  # one subject where Aarav is close to the line
    ids_cache, drift, batch, marked = {}, {}, [], []
    with _keep_given_times():
        for session in sessions:
            if session.pk in skip or (session.date < today - datetime.timedelta(days=7) and rng.random() < 0.02):
                continue
            teacher = next((f.user for f in session.faculty.all() if f.user_id), None)
            late_entry = rng.random() > 0.86
            saved_at = session.ends_at + (datetime.timedelta(days=1, hours=rng.randint(1, 4)) if late_entry else datetime.timedelta(minutes=rng.randint(2, 40)))
            for sid in _ids(session.group, ids_cache):
                chance = habit.get(sid, 0.88) + drift.setdefault((sid, session.group_id), rng.uniform(-0.03, 0.03))
                if sid == aarav.pk and session.group_id == weak:
                    chance = 0.78
                roll = rng.random()
                status = "present" if roll < chance else "late" if roll < chance + 0.025 else "absent"
                batch.append(AttendanceRecord(session_id=session.pk, student_id=sid, status=status, method="manual", marked_by=teacher,
                                              created_at=saved_at, updated_at=saved_at, marked_at=saved_at))
            marked.append(session.pk)
            if len(batch) > 4000:
                AttendanceRecord.objects.bulk_create(batch)
                batch = []
        AttendanceRecord.objects.bulk_create(batch)
    ClassSession.objects.filter(pk__in=marked).update(status="conducted")

    # Leave: one approved duty leave for Aarav, one waiting for Prof. Sethi, one not approved.
    friday = _last(5, today)
    leave = services.submit_leave(aarav, "on_duty", friday, friday, "Represented the department at an inter-college analytics case competition.", user=aarav.user)
    arjun.user.clear_role_cache()
    approvals.decide(arjun.user, leave, "approve", "Approved. Share the certificate with the office.")
    classmates = [s for s in students if s.programme_id == aarav.programme_id and s.batch_id == aarav.batch_id and s.pk != aarav.pk]
    if len(classmates) >= 2:
        monday = _last(1, today)
        services.submit_leave(classmates[0], "medical", monday, monday + datetime.timedelta(days=1), "Viral fever. A doctor's certificate is with me.",
                              user=classmates[0].user)
        other = services.submit_leave(classmates[1], "on_duty", friday, friday, "Volunteering at a college fest.", user=classmates[1].user)
        approvals.decide(arjun.user, other, "reject", "Duty leave covers department and University work only.")
    return f"{len(marked)} registers, {AttendanceRecord.objects.count()} marks, {LeaveRequest.objects.count()} leave requests"


def _ids(group, cache):
    if group.pk not in cache:
        cache[group.pk] = sorted(group.student_ids(), key=str)
    return cache[group.pk]
