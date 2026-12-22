"""Two-step codes: a code works once, and five wrong ones sign the session out."""
import logging
import time

import pyotp
import pytest
from django.test import Client

from core import twostep
from core.models import AuditEvent, User
from core.tests.helpers import SECURITY_LINE, security_lines, sign_in

STEP = 30


@pytest.fixture
def secret():
    return pyotp.random_base32()


@pytest.fixture
def guarded(make_user, secret):
    """An account with two-step sign-in on."""
    user = make_user("guard@test.example", "student", first_name="Gita")
    user.two_step_secret, user.two_step_enabled = secret, True
    user.save()
    return user


def code_at(secret, when):
    return pyotp.TOTP(secret).at(when)


def password_stage(guarded):
    """A browser that has typed the password and is now waiting at the code page."""
    client = Client()
    assert sign_in(client, guarded.email).status_code == 302
    return client


# --- the helper ------------------------------------------------------------------------------------

def test_a_code_works_once_and_then_never_again(guarded, secret):
    now = 1_800_000_000
    assert twostep.verify_code(guarded, code_at(secret, now), now=now) is True
    assert twostep.verify_code(guarded, code_at(secret, now), now=now) is False
    assert User.objects.get(pk=guarded.pk).two_step_last_counter == now // STEP


def test_a_wrong_code_is_refused_and_nothing_is_stored(guarded):
    assert twostep.verify_code(guarded, "000000", now=1_800_000_000) is False
    assert User.objects.get(pk=guarded.pk).two_step_last_counter is None


def test_the_code_of_the_step_before_and_after_is_accepted_but_two_steps_away_is_not(guarded, secret):
    now = 1_800_000_000
    assert twostep.verify_code(guarded, code_at(secret, now - STEP), now=now) is True
    other = User.objects.get(pk=guarded.pk)
    assert twostep.verify_code(other, code_at(secret, now + STEP), now=now) is True
    far = User.objects.get(pk=guarded.pk)
    far.two_step_last_counter = None
    far.save()
    assert twostep.verify_code(far, code_at(secret, now - 2 * STEP), now=now) is False
    assert twostep.verify_code(far, code_at(secret, now + 2 * STEP), now=now) is False


def test_an_older_code_is_refused_after_a_newer_one_was_used(guarded, secret):
    now = 1_800_000_000
    assert twostep.verify_code(guarded, code_at(secret, now), now=now) is True
    assert twostep.verify_code(guarded, code_at(secret, now - STEP), now=now) is False


def test_two_requests_with_the_same_code_cannot_both_succeed(guarded, secret):
    """Both read the account before either saved: only one conditional UPDATE can win."""
    now = 1_800_000_000
    first, second = User.objects.get(pk=guarded.pk), User.objects.get(pk=guarded.pk)
    code = code_at(secret, now)
    assert [twostep.verify_code(first, code, now=now), twostep.verify_code(second, code, now=now)] == [True, False]


def test_an_account_without_a_secret_never_accepts_a_code(make_user):
    assert twostep.verify_code(make_user("plain@test.example", "student"), "123456") is False


def test_a_setup_code_matches_its_step_without_needing_an_account(secret):
    now = 1_800_000_000
    assert twostep.match_code(secret, code_at(secret, now), now=now) == now // STEP
    assert twostep.match_code(secret, " " + code_at(secret, now) + " ", now=now) == now // STEP
    assert twostep.match_code(secret, "abcdef", now=now) is None


# --- the code page --------------------------------------------------------------------------------

def test_the_right_code_signs_the_person_in_once(guarded, secret):
    client = password_stage(guarded)
    assert client.get("/portal/account/").status_code == 302  # held at the code page
    response = client.post("/accounts/two-step/", {"code": pyotp.TOTP(secret).now()})
    assert response.status_code == 302 and client.session["two_step_ok"] is True
    assert client.get("/portal/account/").status_code == 200


def test_the_same_code_typed_in_a_second_browser_is_refused(guarded, secret):
    code = pyotp.TOTP(secret).now()
    first = password_stage(guarded)
    assert first.post("/accounts/two-step/", {"code": code}).status_code == 302
    second = password_stage(guarded)
    response = second.post("/accounts/two-step/", {"code": code})
    assert response.status_code == 200 and "already used" in response.content.decode()
    assert not second.session.get("two_step_ok")


def test_four_wrong_codes_keep_the_page_and_the_fifth_signs_the_session_out(guarded, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    client = password_stage(guarded)
    results = [client.post("/accounts/two-step/", {"code": "000000"}) for _ in range(5)]
    assert [r.status_code for r in results] == [200, 200, 200, 200, 302]
    assert results[-1].url == "/accounts/login/" and "_auth_user_id" not in client.session
    page = client.get("/accounts/login/")
    assert "Too many wrong codes" in page.content.decode()
    assert AuditEvent.objects.filter(action="two_step_failed", actor=guarded).count() == 5
    assert AuditEvent.objects.filter(action="locked", actor=guarded).count() == 1
    lines = security_lines(caplog)
    assert lines.count("FCB-SECURITY event=auth_failure kind=two_step ip=127.0.0.1 account=g***@test.example") == 5
    assert lines[-1] == "FCB-SECURITY event=lockout kind=two_step ip=127.0.0.1 account=g***@test.example"
    assert all(SECURITY_LINE.match(line) for line in lines)


def test_after_the_lock_the_right_code_does_not_help_until_the_time_has_passed(guarded, secret):
    client = password_stage(guarded)
    for _ in range(5):
        client.post("/accounts/two-step/", {"code": "000000"})
    again = password_stage(guarded)
    refused = again.post("/accounts/two-step/", {"code": pyotp.TOTP(secret).now()})
    assert refused.status_code == 302 and refused.url == "/accounts/login/" and "_auth_user_id" not in again.session
    now = time.time()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(time, "time", lambda: now + 15 * 60 + 5)
        later = password_stage(guarded)
        assert later.post("/accounts/two-step/", {"code": code_at(secret, now + 15 * 60 + 5)}).status_code == 302
        assert later.get("/portal/account/").status_code == 200


def test_each_wrong_code_also_counts_towards_the_account_sign_in_limit(guarded, limits):
    limits(login_account={"limit": 3, "seconds": 900, "lock_seconds": 900})
    client = password_stage(guarded)
    results = [client.post("/accounts/two-step/", {"code": "000000"}).status_code for _ in range(3)]
    assert results == [200, 200, 302]
    assert sign_in(Client(), guarded.email).status_code == 429  # the account itself is now locked


def test_a_right_code_forgets_the_wrong_ones(guarded, secret):
    client = password_stage(guarded)
    for _ in range(4):
        client.post("/accounts/two-step/", {"code": "000000"})
    assert client.post("/accounts/two-step/", {"code": pyotp.TOTP(secret).now()}).status_code == 302
    assert AuditEvent.objects.filter(action="locked").count() == 0
    again = password_stage(guarded)
    assert [again.post("/accounts/two-step/", {"code": "000000"}).status_code for _ in range(4)] == [200] * 4


# --- setting it up -------------------------------------------------------------------------------------

def test_setting_up_stores_the_secret_and_the_code_just_used_cannot_sign_in(person):
    client = Client()
    sign_in(client, person.email)
    client.get("/accounts/two-step/setup/")
    pending = client.session["two_step_pending"]
    code = pyotp.TOTP(pending).now()
    done = client.post("/accounts/two-step/setup/", {"code": code})
    assert done.status_code == 200 and len(done.context["codes"]) == 10  # the page that shows the ten recovery codes once
    person.refresh_from_db()
    assert person.two_step_enabled and person.two_step_secret == pending and person.two_step_last_counter
    second = password_stage(person)
    assert second.post("/accounts/two-step/", {"code": code}).status_code == 200  # refused: that code is spent


def test_five_wrong_codes_on_the_setup_page_sign_the_session_out(person):
    client = Client()
    sign_in(client, person.email)
    results = [client.post("/accounts/two-step/setup/", {"code": "000000"}).status_code for _ in range(5)]
    assert results == [200, 200, 200, 200, 302]
    assert "_auth_user_id" not in client.session
    person.refresh_from_db()
    assert not person.two_step_enabled
