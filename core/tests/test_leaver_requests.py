"""Offboarding closes the person's open account requests, so none can be approved after they have left."""
import pytest

from core import email_change, lifecycle, two_step_reset
from core.models import AuditEvent, EmailChange, TwoStepReset
from core.tests.account_cast import turn_on_two_step


@pytest.fixture
def people(make_user):
    student = make_user("leaver@test.example", "student", first_name="Lata")
    turn_on_two_step(student)
    return {
        "office": make_user("office@test.example", "office_staff", first_name="Neha"),
        "dean": make_user("dean@test.example", "dean", first_name="Dara"),
        "student": student,
    }


def test_offboarding_cancels_an_open_two_step_reset_and_email_change(people):
    student, office = people["student"], people["office"]
    reset = two_step_reset.request_reset(student, office, "Lost phone, identity checked at the counter")
    change = email_change.request_change(student, "lata.new@test.example", office, "New address, identity checked")

    lifecycle.offboard(student, office, "Withdrew from the programme")

    assert TwoStepReset.objects.get(pk=reset.pk).status == "cancelled"
    assert EmailChange.objects.get(pk=change.pk).status == "cancelled"
    assert AuditEvent.objects.filter(summary__contains="cancelled: the person has left").count() == 2


def test_a_cancelled_request_can_no_longer_be_approved(people):
    student, office, dean = people["student"], people["office"], people["dean"]
    reset = two_step_reset.request_reset(student, office, "Lost phone, identity checked at the counter")
    lifecycle.offboard(student, office, "Withdrew from the programme")

    with pytest.raises(ValueError):
        two_step_reset.decide(dean, TwoStepReset.objects.get(pk=reset.pk), approve=True)
    assert TwoStepReset.objects.get(pk=reset.pk).status == "cancelled"


def test_a_scheduled_offboarding_in_the_future_leaves_requests_open(people):
    import datetime

    from django.utils import timezone

    student, office = people["student"], people["office"]
    reset = two_step_reset.request_reset(student, office, "Lost phone, identity checked at the counter")
    lifecycle.offboard(student, office, "Leaving next month", timezone.localdate() + datetime.timedelta(days=30))

    assert TwoStepReset.objects.get(pk=reset.pk).status == "pending"
