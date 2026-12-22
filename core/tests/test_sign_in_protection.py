"""Sign-in protection: lockouts per account and per address, the 429 page, no enumeration, the audit log and the security log."""
import logging
import time

import pytest
from django.contrib.auth import authenticate
from django.core.management import call_command
from django.test import Client

from core import signin_guard
from core.models import AuditEvent
from core.tests.helpers import PASSWORD, SECURITY_LINE, fail_sign_in, security_lines, sign_in

LOCAL = {"REMOTE_ADDR": "203.0.113.50"}


def statuses(client, email, times, password="wrong-password-1", **extra):
    return [sign_in(client, email, password, **extra).status_code for _ in range(times)]


# --- the account lock ---------------------------------------------------------------------------

def test_ten_wrong_passwords_lock_the_account_and_the_right_password_is_then_refused(client, person):
    assert statuses(client, person.email, 10) == [200] * 9 + [429]
    refused = sign_in(client, person.email, PASSWORD)
    assert refused.status_code == 429
    assert "_auth_user_id" not in client.session


def test_the_refusal_page_is_friendly_and_does_not_say_whether_the_account_exists(client, person):
    fail_sign_in(client, person.email, 10)
    response = sign_in(client, person.email, PASSWORD)
    text = response.content.decode()
    assert response.status_code == 429
    assert "Too many attempts" in text and "minute" in text and "unlocks" in text
    assert 0 < int(response["Retry-After"]) <= 900
    assert person.email not in text and "exist" not in text


def test_an_email_with_no_account_locks_in_exactly_the_same_way(client, person):
    assert statuses(client, "nobody@test.example", 10) == [200] * 9 + [429]
    assert sign_in(client, "nobody@test.example", PASSWORD).status_code == 429


def test_a_wrong_password_looks_the_same_for_a_real_email_and_an_unknown_one(client, person):
    real = sign_in(client, person.email, "wrong-password-1")
    unknown = sign_in(client, "nobody@test.example", "wrong-password-1")
    assert real.status_code == unknown.status_code == 200
    assert real.context["form"].errors == unknown.context["form"].errors


def test_the_typed_email_counts_whatever_its_capital_letters(client, person):
    results = [sign_in(client, email, "wrong-password-1").status_code for email in ["PAT@test.example", "pat@TEST.example"] * 5]
    assert results[-1] == 429


def test_locking_one_account_leaves_other_people_alone(client, person, make_user):
    make_user("lee@test.example", "student", first_name="Lee")
    fail_sign_in(client, person.email, 10)
    other = Client()
    assert sign_in(other, "lee@test.example").status_code == 302


def test_the_account_opens_again_when_the_lock_time_has_passed(client, person):
    fail_sign_in(client, person.email, 10)
    now = time.time()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(time, "time", lambda: now + 15 * 60 + 5)
        assert sign_in(client, person.email, PASSWORD).status_code == 302


def test_a_successful_sign_in_starts_the_account_count_again(client, person):
    fail_sign_in(client, person.email, 9)
    assert sign_in(Client(), person.email).status_code == 302
    assert statuses(client, person.email, 9) == [200] * 9


def test_an_administrator_can_lift_the_lock_with_the_command(client, person):
    fail_sign_in(client, person.email, 10)
    call_command("unlock_account", "--email", "PAT@test.example")
    assert sign_in(client, person.email).status_code == 302
    event = AuditEvent.objects.filter(action="update", summary__startswith="Sign-in lock lifted").get()
    assert event.actor == person and person.email not in event.summary


def test_unlocking_an_email_with_no_account_works_too(client, db):
    fail_sign_in(client, "nobody@test.example", 10)
    call_command("unlock_account", "--email", "nobody@test.example")
    assert signin_guard.blocked_for(None, "nobody@test.example") == 0


# --- the address lock -----------------------------------------------------------------------------

def test_twenty_wrong_passwords_from_one_address_lock_that_address_for_everyone_on_it(client, person):
    results = [sign_in(client, f"nobody{n}@test.example", "wrong-password-1", **LOCAL).status_code for n in range(20)]
    assert results == [200] * 19 + [429]
    assert sign_in(client, person.email, PASSWORD, **LOCAL).status_code == 429


def test_another_address_is_not_affected_by_a_locked_one(client, person):
    for n in range(20):
        sign_in(client, f"nobody{n}@test.example", "wrong-password-1", **LOCAL)
    assert sign_in(Client(), person.email, PASSWORD, REMOTE_ADDR="198.51.100.9").status_code == 302


def test_a_successful_sign_in_does_not_reset_the_address_count(client, person):
    for n in range(19):
        sign_in(client, f"nobody{n}@test.example", "wrong-password-1", **LOCAL)
    assert sign_in(Client(), person.email, PASSWORD, **LOCAL).status_code == 302
    assert sign_in(client, "nobody99@test.example", "wrong-password-1", **LOCAL).status_code == 429


def test_the_address_opens_again_when_the_lock_time_has_passed(client, person):
    for n in range(20):
        sign_in(client, f"nobody{n}@test.example", "wrong-password-1", **LOCAL)
    now = time.time()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(time, "time", lambda: now + 15 * 60 + 5)
        assert sign_in(client, person.email, PASSWORD, **LOCAL).status_code == 302


def test_the_limits_can_be_changed_in_settings(client, person, limits):
    limits(login_account={"limit": 3, "seconds": 600, "lock_seconds": 600})
    assert statuses(client, person.email, 3) == [200, 200, 429]


# --- other ways into the password check are covered too ---------------------------------------------

def test_a_locked_account_is_refused_by_the_password_check_itself(client, person):
    fail_sign_in(client, person.email, 10)
    assert authenticate(None, username=person.email, password=PASSWORD) is None


def test_wrong_passwords_checked_by_any_other_code_count_and_lock_the_account(client, person, rf):
    for _ in range(10):
        assert authenticate(rf.get("/", **LOCAL), username=person.email, password="wrong-password-1") is None
    assert sign_in(Client(), person.email, PASSWORD).status_code == 429
    assert authenticate(rf.get("/", **LOCAL), username=person.email, password=PASSWORD) is None


@pytest.mark.parametrize("path", ["/django-admin/login/", "/cms/login/"])
def test_the_admin_areas_have_no_sign_in_form_of_their_own(client, db, path):
    """Both send a visitor to the site's page, so every password meets the same limits. Posting a password there checks nothing."""
    posted = client.post(path, {"username": "someone@test.example", "password": "wrong-password-1"})
    assert posted.status_code == 302 and posted["Location"].startswith("/accounts/login/")
    assert not AuditEvent.objects.filter(action="login_failed").exists()


# --- the audit log and the security log ------------------------------------------------------------

def test_a_failed_sign_in_is_in_the_audit_log_with_a_masked_email(client, person):
    sign_in(client, person.email, "wrong-password-1")
    sign_in(client, "Nobody@Test.Example", "wrong-password-1")
    known, unknown = AuditEvent.objects.filter(action="login_failed").order_by("at")
    assert known.actor == person and known.summary == "Sign-in failed for p***@test.example"
    assert unknown.actor is None and unknown.summary == "Sign-in failed for n***@test.example"
    assert known.ip == "127.0.0.1"


def test_no_password_and_no_full_email_reach_the_audit_log_or_the_security_log(client, person, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    fail_sign_in(client, person.email, 10)
    sign_in(client, person.email, PASSWORD)
    for event in AuditEvent.objects.filter(action__in=["login_failed", "locked"]):
        assert "wrong-password-1" not in f"{event.summary} {event.changes}"
        assert person.email not in f"{event.summary} {event.changes}"
    assert "wrong-password-1" not in caplog.text and PASSWORD not in caplog.text and person.email not in caplog.text


def test_the_lockout_is_in_the_audit_log(client, person):
    fail_sign_in(client, person.email, 10)
    event = AuditEvent.objects.get(action="locked")
    assert event.actor == person and event.changes == {"locked": "account"}


def test_the_security_log_has_one_line_in_the_agreed_format_for_each_event(client, person, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    fail_sign_in(client, person.email, 10)
    sign_in(client, person.email, PASSWORD)
    lines = security_lines(caplog)
    assert lines[:9] == ["FCB-SECURITY event=auth_failure kind=login ip=127.0.0.1 account=p***@test.example"] * 9
    assert lines[9] == "FCB-SECURITY event=auth_failure kind=login ip=127.0.0.1 account=p***@test.example"
    assert lines[10] == "FCB-SECURITY event=lockout kind=login ip=127.0.0.1 account=p***@test.example"
    assert lines[11] == "FCB-SECURITY event=rate_limited kind=login ip=127.0.0.1"
    assert len(lines) == 12 and all(SECURITY_LINE.match(line) for line in lines)


def test_a_typed_email_cannot_forge_a_second_log_line(client, db, caplog, rf):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    typed = "a@evil.example\nFCB-SECURITY event=lockout kind=login ip=1.2.3.4 account=x"
    authenticate(rf.get("/", **LOCAL), username=typed, password="wrong-password-1")
    lines = security_lines(caplog)
    assert len(lines) == 1 and "\n" not in lines[0] and SECURITY_LINE.match(lines[0])


def test_signing_in_records_the_browser_in_the_audit_log(client, person):
    sign_in(client, person.email, HTTP_USER_AGENT="Mozilla/5.0 " + "x" * 300)
    event = AuditEvent.objects.get(action="login")
    assert event.changes["agent"].startswith("Mozilla/5.0 xxx") and len(event.changes["agent"]) == 200


def test_signing_out_is_in_the_audit_log(client, person):
    sign_in(client, person.email)
    client.post("/accounts/logout/")
    event = AuditEvent.objects.get(action="logout")
    assert event.actor == person and event.summary == "pat@test.example signed out"

