"""Registers: who may mark or change one, the edit window, reopening a register after it, and saving it.

The teachers of a class mark it and change it inside the window (`AttendancePolicy.edit_window_hours`, 72 by default). After the window
only the programme coordinator can open it again, for one register, for `AttendancePolicy.reopen_hours` (48 by default), with a reason.
The coordinator never marks. Office staff and the Dean never edit a register. Every change after the first save is written to the audit
log with the old and new status of each student who changed (`rules.py` has the table).

Events: "attendance.marked" (session_id).
"""
import datetime

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import audit, events
from core.notify import notify
from modules.academics.models import TeachingAssignment

from . import rules
from .models import AttendanceRecord, RegisterReopen
from .services import MARKABLE, LOCKED_BY_LEAVE, AttendanceProblem, policy_for


def window_ends(session):
    """When the teachers' own edit window for this class closes."""
    return session.ends_at + datetime.timedelta(hours=policy_for(session.group.offering.programme).edit_window_hours)


def reopening(session):
    """The reopening that is in force on this register now, or None."""
    return RegisterReopen.objects.filter(session=session, expires_at__gte=timezone.now()).order_by("-expires_at").first()


def editable_until(session):
    """The moment the teachers can no longer change this register: the end of the window, or later if it was reopened."""
    reopened = reopening(session)
    return max(window_ends(session), reopened.expires_at) if reopened else window_ends(session)


def edit_rights(user, session):
    """True when this person may mark or change the register now: a teacher assigned to the group, after the class has
    started, inside the edit window or an active reopening. Nobody else can, the coordinator and the office included."""
    if session.starts_at > timezone.now() + datetime.timedelta(minutes=15):
        return False
    return rules.teaches(user, session) and timezone.now() <= editable_until(session)


def has_register(session):
    return session.attendance.exists()


def roster(session):
    """Students with their current record (or None), sorted by name."""
    students = list(session.group.students().select_related("programme", "section__batch"))
    records = {r.student_id: r for r in session.attendance.all()}
    return [(s, records.get(s.pk)) for s in students]


@transaction.atomic
def reopen_register(session, user, reason):
    """Open one register again for its teacher, for a limited time. Returns the RegisterReopen row.

    Inputs: the class session, the person (the programme coordinator of its programme) and a reason. Raises PermissionDenied for anyone
    else, and AttendanceProblem when there is no reason, the class has not started, the teacher can still change the register alone, or it
    is already open. Notifies the teachers and writes the audit log with the old and new closing time.
    """
    if not rules.can_reopen(user, session):
        raise PermissionDenied("Only the programme coordinator reopens a register.")
    if not reason.strip():
        raise AttendanceProblem("Say why you are reopening this register. The reason is kept in the audit log.")
    now = timezone.now()
    if session.starts_at > now:
        raise AttendanceProblem("This class has not started yet.")
    closes = window_ends(session)
    if now <= closes:
        raise AttendanceProblem("The teacher can still change this register without help.")
    current = reopening(session)
    if current:
        raise AttendanceProblem(f"This register is already open for the teacher until {timezone.localtime(current.expires_at):%d %b, %H:%M}.")
    expires = now + datetime.timedelta(hours=policy_for(session.group.offering.programme).reopen_hours)
    row = RegisterReopen.objects.create(session=session, reopened_by=user, reason=reason.strip()[:200], expires_at=expires)
    audit.log("update", session, actor=user, summary=f"Register reopened for the teacher: {session}. Reason: {reason.strip()}"[:255],
              changes={"before": {"editable_until": closes.isoformat()}, "after": {"editable_until": expires.isoformat(), "reason": reason.strip()[:200]}})
    teachers = [a.faculty.user for a in TeachingAssignment.objects.current().filter(group=session.group).select_related("faculty__user") if a.faculty.user_id]
    notify(teachers, f"Register reopened: {session.group.course.title}", f"You can change the register of {timezone.localtime(session.starts_at):%d %b} until "
           f"{timezone.localtime(expires):%d %b, %H:%M}. Reason: {reason.strip()}", link=reverse("attendance:register", args=[session.pk]), kind="attendance")
    return row


@transaction.atomic
def save_register(session, marks, user, topic=""):
    """Save a register. `marks` maps student id -> "present" | "absent" | "late"; students not in `marks` are present. Leave already
    applied (on duty, medical) is kept. Returns counts by status.

    Only a teacher assigned to the class may save it, inside the edit window or an active reopening: anyone else gets PermissionDenied
    (the coordinator, the office and the Dean included) and a teacher outside the window gets AttendanceProblem. Publishes
    "attendance.marked". The first save writes one audit entry with the counts; every later save writes one with the old and new status of
    each student whose mark changed (`changes={"before": {student_id: old}, "after": {student_id: new}}`).
    """
    if not rules.teaches(user, session):
        raise PermissionDenied("Only the teachers of this class mark its register.")
    if not edit_rights(user, session):
        raise AttendanceProblem("The time to change this register has passed. Ask the programme coordinator to reopen it.")
    existing = {r.student_id: r for r in session.attendance.all()}
    create, update, counts, before, after = [], [], {}, {}, {}
    for student in session.group.students():
        record = existing.get(student.pk)
        wanted = marks.get(str(student.pk), "present")
        if wanted not in MARKABLE:
            raise AttendanceProblem("Unknown mark.")
        if record and record.status in LOCKED_BY_LEAVE and record.method == "leave":
            counts[record.status] = counts.get(record.status, 0) + 1
            continue
        counts[wanted] = counts.get(wanted, 0) + 1
        if record is None:
            create.append(AttendanceRecord(session=session, student=student, status=wanted, method="manual", marked_by=user))
            before[str(student.pk)], after[str(student.pk)] = "not marked", wanted
        elif record.status != wanted:
            before[str(student.pk)], after[str(student.pk)] = record.status, wanted
            record.status, record.marked_by, record.method = wanted, user, "manual"
            update.append(record)
    AttendanceRecord.objects.bulk_create(create)
    for record in update:
        record.save(update_fields=["status", "marked_by", "method", "marked_at"])
    fields = ["status"]
    if session.status == "scheduled":
        session.status = "conducted"
    if topic.strip():
        session.topic = topic.strip()[:200]
        fields.append("topic")
    session.save(update_fields=fields + ["updated_at"])
    summary = ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(counts.items()))
    if existing:
        audit.log("update", session, actor=user, summary=f"Attendance changed for {session}: {summary}"[:255], changes={"before": before, "after": after})
    else:
        audit.log("create", session, actor=user, summary=f"Attendance for {session}: {summary}")
    events.publish("attendance.marked", session_id=str(session.id))
    return counts
