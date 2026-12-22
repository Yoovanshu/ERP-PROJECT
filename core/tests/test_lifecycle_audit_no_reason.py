"""Leaving, coming back and a change of student status: the audit log says a reason was given, never what it was.

The words stay on the record (the Offboarding row, the status history), where anonymising a person scrubs them. Copied into the audit log,
which nobody can change, they would outlive the scrub.
"""
import datetime
import json

import pytest
from django.utils import timezone

from core import lifecycle, personal_data
from core.models import AuditEvent
from modules.people import services as people_services
from modules.people.models import StudentStatusHistory

SECRET = "mother in hospital with cancer"


@pytest.fixture
def officer(make_user):
    return make_user("dpo@test.example", "faculty", "data_protection_officer")


def log_text():
    return " ".join(f"{e.summary} {json.dumps(e.changes)}" for e in AuditEvent.objects.all())


def test_scheduling_doing_and_undoing_a_leaving_write_no_reason_to_the_audit_log(student, office):
    soon = timezone.localdate() + datetime.timedelta(days=5)
    lifecycle.offboard(student.user, office, f"Withdrew: {SECRET}", leaving_on=soon)
    assert SECRET not in log_text()
    scheduled = AuditEvent.objects.get(object_type="core.Offboarding", action="create")
    assert scheduled.changes["after"]["reason_given"] is True
    lifecycle.cancel_scheduled(lifecycle.pending(student.user), office, f"Called off: {SECRET}")
    assert SECRET not in log_text()


def test_offboarding_now_and_switching_on_again_write_no_reason_to_the_audit_log(student, office):
    lifecycle.offboard(student.user, office, f"Withdrew: {SECRET}")
    lifecycle.reactivate(student.user, office, f"Came back: {SECRET}")
    assert SECRET not in log_text()
    done = AuditEvent.objects.filter(object_type="core.User", summary__startswith="Offboarded").get()
    back = AuditEvent.objects.filter(object_type="core.User", summary__startswith="Account switched on again").get()
    assert done.changes["after"]["reason_given"] is True and back.changes["after"]["reason_given"] is True
    assert done.actor == office


def test_a_status_change_writes_no_reason_to_the_audit_log_and_the_history_keeps_it_until_anonymised(student, office, officer, structure):
    people_services.change_status(student, "on_leave", f"Medical leave: {SECRET}", by=office)
    assert SECRET not in log_text()
    event = AuditEvent.objects.filter(object_type="people.Student", object_id=str(student.pk)).latest("at")
    assert event.changes["after"] == {"status": "on_leave", "reason_given": True}
    assert SECRET in StudentStatusHistory.objects.get(student=student).reason
    personal_data.anonymise_person(student.user, "Rights request RR-1", officer)
    assert SECRET not in StudentStatusHistory.objects.get(student=student).reason
    assert SECRET not in log_text()
