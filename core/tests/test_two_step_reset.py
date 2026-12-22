"""A lost two-step device: a reset needs two people. Who may ask, who may decide, what approval does, and what never happens."""
import datetime

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.test import Client
from django.utils import timezone

from core import account_requests, events, recovery_codes, signin_guard, two_step_reset
from core.models import AuditEvent, Notification, RecoveryCode, TwoStepReset

from .account_cast import build_cast, fresh, login, turn_on_two_step


@pytest.fixture
def cast(make_user):
    return build_cast(make_user)


@pytest.fixture
def asked(cast):
    """A reset the office asked for on behalf of the student, waiting for a decision."""
    return two_step_reset.request_reset(cast.person, cast.office, "Checked her ID card at the counter")


def story(person):
    return list(TwoStepReset.objects.filter(user=person))


# --- who may ask ---------------------------------------------------------------------------------------

def test_the_person_can_ask_for_their_own_reset(cast):
    reset = two_step_reset.request_reset(cast.person, cast.person)
    assert reset.status == "pending" and reset.requested_by == cast.person and reset.reason == two_step_reset.SELF_REASON
    assert reset.expires_at > timezone.now() + datetime.timedelta(days=6, hours=23)
    assert fresh(cast.person).two_step_enabled  # asking changes nothing


def test_office_staff_can_ask_for_an_ordinary_account_with_a_reason(cast):
    reset = two_step_reset.request_reset(cast.person, cast.office, "Checked her ID card")
    assert reset.requested_by == cast.office and reset.reason == "Checked her ID card"


def test_asking_for_someone_else_needs_a_reason(cast):
    with pytest.raises(ValueError, match="Write why"):
        two_step_reset.request_reset(cast.person, cast.office, "  ")
    assert not story(cast.person)


@pytest.mark.parametrize("target, asker", [("dean", "office"), ("admin", "office"), ("admin", "dean"), ("dean", "other_dean"), ("person", "teacher")])
def test_nobody_asks_for_an_account_they_may_not_manage(cast, target, asker):
    victim = getattr(cast, target)
    turn_on_two_step(victim)
    with pytest.raises(PermissionDenied):
        two_step_reset.request_reset(victim, getattr(cast, asker), "I know them")
    assert not story(victim)


def test_only_one_request_waits_at_a_time_and_two_step_must_be_on(cast, make_user):
    two_step_reset.request_reset(cast.person, cast.person)
    with pytest.raises(ValueError, match="already waiting"):
        two_step_reset.request_reset(cast.person, cast.office, "Again")
    plain = make_user("plain@test.example", "student")
    with pytest.raises(ValueError, match="not turned on"):
        two_step_reset.request_reset(plain, plain)


def test_asking_is_audited_and_the_right_people_are_told(cast):
    mail.outbox.clear()
    reset = two_step_reset.request_reset(cast.person, cast.office, "Checked her ID card")
    entry = AuditEvent.objects.get(object_type="core.TwoStepReset", object_id=str(reset.pk))
    assert entry.actor == cast.office and entry.action == "create" and entry.changes["after"]["status"] == "pending"
    assert "p***@test.example" in entry.summary and "pat@test.example" not in entry.summary
    told = {n.user.email for n in Notification.objects.filter(title__startswith="Two-step reset waiting")}
    assert told == {cast.dean.email, cast.other_dean.email, cast.admin.email}  # not the office staff who asked, not the person
    assert Notification.objects.filter(user=cast.person, title__startswith="A two-step reset was asked").exists()
    assert cast.person.email in [address for m in mail.outbox for address in m.to]


# --- who may decide ---------------------------------------------------------------------------------------

def test_the_requester_cannot_approve_their_own_request(cast):
    reset = two_step_reset.request_reset(cast.person, cast.dean, "Checked her ID card")
    with pytest.raises(PermissionDenied, match="You made this request"):
        two_step_reset.decide(cast.dean, reset, True)
    assert fresh(cast.person).two_step_enabled and fresh_status(reset) == "pending"


def test_the_person_cannot_approve_or_turn_down_their_own_reset(cast):
    reset = two_step_reset.request_reset(cast.person, cast.office, "Checked her ID card")
    for approve in (True, False):
        with pytest.raises(PermissionDenied, match="about their own account"):
            two_step_reset.decide(cast.person, reset, approve, "no")
    assert fresh_status(reset) == "pending"


def test_a_dean_whose_own_account_it_is_cannot_approve_it(cast):
    turn_on_two_step(cast.dean)
    reset = two_step_reset.request_reset(cast.dean, cast.dean)
    with pytest.raises(PermissionDenied, match="about their own account"):
        two_step_reset.decide(cast.dean, reset, True)
    two_step_reset.decide(cast.admin, reset, True)  # a different person with the authority can
    assert not fresh(cast.dean).two_step_enabled


@pytest.mark.parametrize("who", ["clerk", "teacher"])
def test_office_staff_and_everyone_else_cannot_approve(cast, asked, who):
    with pytest.raises(PermissionDenied, match="Only the Dean or a super admin"):
        two_step_reset.decide(getattr(cast, who), asked, True)
    assert fresh_status(asked) == "pending" and fresh(cast.person).two_step_enabled


def test_office_staff_who_asked_cannot_approve_either(cast, asked):
    with pytest.raises(PermissionDenied):
        two_step_reset.decide(cast.office, asked, True)
    assert fresh_status(asked) == "pending"


def test_a_dean_can_approve(cast, asked):
    assert two_step_reset.decide(cast.dean, asked, True).status == "approved"
    assert not fresh(cast.person).two_step_enabled


def test_the_super_admin_can_approve(cast, asked):
    assert two_step_reset.decide(cast.admin, asked, True).status == "approved"
    assert not fresh(cast.person).two_step_enabled


def test_a_dean_whose_role_has_ended_cannot_approve(cast, asked):
    cast.dean.role_assignments.update(valid_until=timezone.localdate() - datetime.timedelta(days=1))
    cast.dean.clear_role_cache()
    with pytest.raises(PermissionDenied):
        two_step_reset.decide(cast.dean, asked, True)


def test_an_account_that_is_switched_off_decides_nothing(cast, asked):
    cast.dean.is_active = False
    cast.dean.save()
    with pytest.raises(PermissionDenied):
        two_step_reset.decide(cast.dean, asked, True)


# --- what approval does ------------------------------------------------------------------------------------

def test_approval_turns_two_step_off_retires_codes_ends_sessions_and_keeps_the_password(cast, asked, django_capture_on_commit_callbacks):
    codes = recovery_codes.make_codes(cast.person, by=cast.person)
    browser = login(Client(), cast.person)
    assert browser.get("/portal/account/").status_code == 200
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        two_step_reset.decide(cast.dean, asked, True)
    person = fresh(cast.person)
    assert person.two_step_enabled is False and person.two_step_secret == "" and person.two_step_last_counter is None
    assert recovery_codes.remaining(person) == 0 and RecoveryCode.objects.filter(user=person, retired_at__isnull=False).count() == 10
    assert recovery_codes.use(person, codes[0]) is False
    assert browser.get("/portal/account/")["Location"].startswith("/accounts/login/")  # signed out on every device
    assert person.check_password("fcb-test-2026")  # the password is not changed
    reset = TwoStepReset.objects.get(pk=asked.pk)
    assert reset.status == "approved" and reset.decided_by == cast.dean and reset.decided_at


def test_approval_publishes_the_event_the_passkeys_listen_for(cast, asked, django_capture_on_commit_callbacks):
    seen = []

    def listener(user_id):
        seen.append(user_id)

    events.subscribe("account.two_step_reset")(listener)
    try:
        with django_capture_on_commit_callbacks(execute=True):
            two_step_reset.decide(cast.dean, asked, True)
    finally:
        events._handlers["account.two_step_reset"].remove(listener)
    assert seen == [cast.person.pk]


def test_the_person_the_requester_and_the_approver_are_all_told(cast, asked):
    mail.outbox.clear()
    two_step_reset.decide(cast.dean, asked, True)
    titles = {(n.user.email, n.title) for n in Notification.objects.exclude(title__startswith="Two-step reset waiting")}
    assert (cast.person.email, "Your two-step sign-in was reset") in titles
    assert (cast.office.email, "Two-step reset approved") in titles
    assert (cast.dean.email, "You approved a two-step reset") in titles
    to_person = [m for m in mail.outbox if m.to == [cast.person.email] and "reset" in m.subject.lower()]
    assert to_person and "Your password was not changed" in to_person[0].body and "signed out on every device" in to_person[0].body


def test_approval_is_audited_with_before_and_after_and_no_secret(cast, asked):
    secret = cast.person.two_step_secret
    two_step_reset.decide(cast.dean, asked, True)
    entries = AuditEvent.objects.filter(actor=cast.dean).order_by("id")
    reset_row = entries.get(action="approve")
    account_row = entries.get(object_type="core.User", summary__startswith="Two-step sign-in reset")
    assert reset_row.changes == {"before": {"status": "pending"}, "after": {"status": "approved"}}
    assert account_row.changes["before"]["two_step_enabled"] is True and account_row.changes["after"]["two_step_enabled"] is False
    assert entries.filter(action="sessions_ended").exists()
    assert secret not in str(AuditEvent.objects.values_list("summary", "changes"))


def test_the_sign_in_locks_are_lifted_after_a_reset(cast, asked):
    from core import ratelimit

    key = ratelimit.email_key(cast.person.email)
    ratelimit.block(f"rl:two_step:{key}", 900)
    assert signin_guard.two_step_locked(cast.person)
    two_step_reset.decide(cast.dean, asked, True)
    assert not signin_guard.two_step_locked(cast.person)


def test_office_staff_are_sent_straight_to_set_up_two_step_again(cast, settings):
    settings.FCB = {**settings.FCB, "REQUIRE_TWO_STEP_FOR_STAFF": True}
    turn_on_two_step(cast.office)
    reset = two_step_reset.request_reset(cast.office, cast.office)
    two_step_reset.decide(cast.admin, reset, True)
    client = Client()
    client.force_login(fresh(cast.office))
    assert client.get("/portal/office/")["Location"] == "/accounts/two-step/setup/"
    assert "set up two-step sign-in again" in Notification.objects.get(user=cast.office, title="Your two-step sign-in was reset").body


def test_a_decision_cannot_be_taken_twice(cast, asked):
    two_step_reset.decide(cast.dean, asked, True)
    with pytest.raises(ValueError, match="already been dealt with"):
        two_step_reset.decide(cast.admin, asked, True)
    with pytest.raises(ValueError, match="already been dealt with"):
        two_step_reset.decide(cast.admin, asked, False, "too late")


# --- turning it down ---------------------------------------------------------------------------------------

def test_turning_down_needs_a_reason_changes_nothing_and_tells_the_person(cast, asked):
    with pytest.raises(ValueError, match="Say why"):
        two_step_reset.decide(cast.dean, asked, False, "")
    mail.outbox.clear()
    result = two_step_reset.decide(cast.dean, asked, False, "I could not reach her on the number we have")
    assert result.status == "rejected" and result.decision_note.startswith("I could not reach")
    person = fresh(cast.person)
    assert person.two_step_enabled and person.two_step_secret == cast.secret
    assert Notification.objects.filter(user=cast.person, title="Two-step reset turned down", body__contains="I could not reach").exists()
    assert AuditEvent.objects.filter(action="reject", object_id=str(asked.pk)).exists()
    assert not AuditEvent.objects.filter(action="sessions_ended").exists()


# --- expiry ----------------------------------------------------------------------------------------------

def test_a_request_expires_after_seven_days_and_does_nothing(cast, asked):
    TwoStepReset.objects.filter(pk=asked.pk).update(expires_at=timezone.now() - datetime.timedelta(minutes=1))
    with pytest.raises(ValueError, match="expired"):
        two_step_reset.decide(cast.dean, asked, True)
    assert fresh_status(asked) == "expired" and fresh(cast.person).two_step_enabled
    assert AuditEvent.objects.filter(object_id=str(asked.pk), summary__contains="expired").exists()


def test_the_scheduled_job_expires_old_requests_and_a_new_one_may_then_be_asked(cast, asked):
    TwoStepReset.objects.filter(pk=asked.pk).update(expires_at=timezone.now() - datetime.timedelta(seconds=1))
    assert account_requests.expire_job() == "1 account request(s) expired"
    assert account_requests.expire_job() == "0 account request(s) expired"  # running twice changes nothing more
    assert two_step_reset.request_reset(cast.person, cast.person).status == "pending"
    assert fresh(cast.person).two_step_enabled


def test_an_expired_request_is_not_in_the_queue(cast, asked):
    TwoStepReset.objects.filter(pk=asked.pk).update(expires_at=timezone.now() - datetime.timedelta(seconds=1))
    assert account_requests.waiting_for(cast.dean) == []


# --- cancelling ----------------------------------------------------------------------------------------------

def test_the_requester_or_the_person_can_cancel_and_nobody_else(cast, asked):
    with pytest.raises(PermissionDenied):
        account_requests.cancel(cast.dean, asked)
    with pytest.raises(PermissionDenied):
        account_requests.cancel(cast.teacher, asked)
    account_requests.cancel(cast.person, asked)
    assert fresh_status(asked) == "cancelled"
    with pytest.raises(ValueError, match="no longer open"):
        account_requests.cancel(cast.office, asked)
    with pytest.raises(ValueError, match="already been dealt with"):
        two_step_reset.decide(cast.dean, asked, True)


def fresh_status(reset):
    return TwoStepReset.objects.get(pk=reset.pk).status
