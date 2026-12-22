"""Passkeys: signing in with one (both steps), as the second step, and everything that must be refused."""
import logging

import pyotp
import pytest
from django.test import Client

from core import passkeys
from core.models import AuditEvent, Passkey
from core.tests.helpers import PASSWORD, fail_sign_in, security_lines, sign_in
from core.tests.passkey_helpers import SECURITY_LINE, URLS, add_passkey, confirm, post_json, sign_in_with, signed_in
from core.tests.soft_authenticator import SoftAuthenticator


@pytest.fixture
def user(person):
    return person


@pytest.fixture
def device(user):
    """A passkey that `user` added, on a pretend phone."""
    browser = signed_in(user)
    confirm(browser)
    return add_passkey(browser, "My iPhone")


def guarded_user(make_user):
    """An office account with two-step sign-in on, and a passkey."""
    guarded = make_user("guard@test.example", "office_staff")
    secret = pyotp.random_base32()
    guarded.two_step_secret, guarded.two_step_enabled = secret, True
    guarded.save()
    return guarded, secret


# --- signing in with a passkey: both steps -------------------------------------------------

def test_a_passkey_signs_the_person_in_with_no_email_and_no_password(user, device):
    client, response, answer = sign_in_with(device)
    assert response.status_code == 200 and answer == {"ok": True, "redirect": "/portal/"}
    assert int(client.session["_auth_user_id"]) == user.pk and client.session["two_step_ok"] is True
    assert client.get("/portal/account/").status_code == 200


def test_the_options_for_signing_in_name_this_site_require_user_verification_and_list_no_credentials(user, device):
    _, answer = post_json(Client(), URLS["sign_in_options"])
    options = answer["options"]
    assert options["rpId"] == "localhost" and options["userVerification"] == "required" and options.get("allowCredentials", []) == []


def test_a_passkey_counts_as_both_steps_even_for_someone_who_has_two_step_sign_in_on(make_user):
    guarded, _ = guarded_user(make_user)
    browser = Client()
    browser.post("/accounts/login/", {"username": guarded.email, "password": PASSWORD})
    browser.post("/accounts/two-step/", {"code": pyotp.TOTP(guarded.two_step_secret).now()})
    confirm(browser)
    device = add_passkey(browser, "Office phone")
    client, _, answer = sign_in_with(device)
    assert answer["ok"] and client.session["two_step_ok"] is True
    assert client.get("/portal/account/").status_code == 200  # not held at the code page


def test_the_sign_in_is_audited_with_the_method_and_the_count_and_date_are_kept(user, device):
    client, _, _ = sign_in_with(device, counter=5, query="")
    event = AuditEvent.objects.filter(action="login", actor=user).latest("at")
    assert event.changes["method"] == "passkey" and "agent" in event.changes
    row = Passkey.objects.get()
    assert row.sign_count == 5 and row.last_used_at is not None
    assert "Last used" in client.get("/portal/account/").content.decode()


def test_next_is_followed_but_only_inside_this_site(user, device):
    _, _, answer = sign_in_with(device, query="?next=/portal/account/")
    assert answer["redirect"] == "/portal/account/"
    _, _, answer = sign_in_with(device, counter=2, query="?next=https://evil.example/steal")
    assert answer["redirect"] == "/portal/"


# --- what must be refused -------------------------------------------------------------------

def test_a_removed_passkey_never_signs_anyone_in(user, device, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    passkeys.retire(Passkey.objects.get(), by=user)
    client, response, answer = sign_in_with(device)
    assert response.status_code == 400 and not answer["ok"] and "_auth_user_id" not in client.session
    assert "FCB-SECURITY event=auth_failure kind=passkey ip=127.0.0.1 account=p***@test.example" in security_lines(caplog)
    event = AuditEvent.objects.filter(action="login_failed", actor=user).get()
    assert event.changes == {"method": "passkey", "reason": "retired"}


def test_a_passkey_nobody_registered_is_refused(user, device, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    client, response, answer = sign_in_with(SoftAuthenticator())
    assert response.status_code == 400 and "_auth_user_id" not in client.session
    assert "FCB-SECURITY event=auth_failure kind=passkey ip=127.0.0.1 account=-" in security_lines(caplog)
    assert AuditEvent.objects.filter(action="login_failed").get().changes["reason"] == "unknown" and not AuditEvent.objects.filter(action="login_failed").get().actor


def test_the_sign_count_must_go_up(user, device, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    assert sign_in_with(device, counter=5)[2]["ok"]
    for stale in (5, 3):
        client, response, answer = sign_in_with(device, counter=stale)
        assert response.status_code == 400 and "_auth_user_id" not in client.session
    assert AuditEvent.objects.filter(action="login_failed", changes__reason="counter").count() == 2
    assert Passkey.objects.get().sign_count == 5
    assert sign_in_with(device, counter=6)[2]["ok"]


def test_a_device_that_always_reports_zero_is_accepted(user, device):
    assert sign_in_with(device, counter=0)[2]["ok"] and sign_in_with(device, counter=0)[2]["ok"]
    assert Passkey.objects.get().sign_count == 0


@pytest.mark.parametrize("breakage", [{"origin": "https://evil.example"}, {"rp_id": "evil.example"}, {"verified": False}, {"challenge": "AAAA"}],
                         ids=["wrong origin", "wrong relying party", "no user verification", "wrong challenge"])
def test_an_answer_that_does_not_check_out_is_refused(user, device, breakage):
    client, response, answer = sign_in_with(device, **breakage)
    assert response.status_code == 400 and not answer["ok"] and "_auth_user_id" not in client.session
    assert AuditEvent.objects.filter(action="login_failed", changes__method="passkey").count() == 1


def test_an_answer_cannot_be_replayed(user, device):
    client = Client()
    _, answer = post_json(client, URLS["sign_in_options"])
    credential = device.get(answer["options"], counter=1)
    assert post_json(client, URLS["sign_in_verify"], {"credential": credential})[1]["ok"]
    second = Client()
    assert post_json(second, URLS["sign_in_verify"], {"credential": credential})[0].status_code == 400  # no challenge in that browser
    assert "_auth_user_id" not in second.session


def test_a_user_handle_that_is_not_the_passkeys_is_refused(user, device):
    other = SoftAuthenticator()
    other.handle = b"someone else entirely"
    device.handle = other.handle
    _, response, _ = sign_in_with(device)
    assert response.status_code == 400
    assert AuditEvent.objects.filter(action="login_failed", changes__reason="user_handle").count() == 1


def test_an_inactive_account_cannot_use_its_passkey(user, device):
    user.is_active = False
    user.save()
    client, response, _ = sign_in_with(device)
    assert response.status_code == 400 and "_auth_user_id" not in client.session


def test_guessing_the_password_does_not_lock_the_owner_out_of_their_passkey(user, device):
    """Ten wrong passwords lock the PASSWORD for 15 minutes, for anyone typing the email. A passkey is a proof of identity and keeps working
   . Wrong passkeys have their own lock (passkey_fail_account)."""
    fail_sign_in(Client(), user.email, 10)
    client, response, answer = sign_in_with(device)
    assert response.status_code == 200 and "_auth_user_id" in client.session


def test_a_locked_address_cannot_use_a_passkey_either(user, device):
    for number in range(20):  # 20 wrong passwords from one address lock it, whatever emails were typed
        sign_in(Client(), f"nobody{number}@test.example", "wrong-password-1")
    _, answer = post_json(Client(), URLS["sign_in_options"])
    assert answer["ok"] is False


def test_the_limit_on_challenges_from_one_address_is_enforced(user, device, limits):
    limits(passkey_ip={"limit": 3, "seconds": 900})
    codes = [post_json(Client(), URLS["sign_in_options"])[0].status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]


# --- a passkey that does not work never locks the other way in --------------------------------

def test_refused_passkeys_lock_passkeys_only_never_the_password(user, device, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    stranger = SoftAuthenticator()
    for _ in range(20):
        sign_in_with(stranger)
    _, answer = post_json(Client(), URLS["sign_in_options"])
    assert answer["ok"] is False and "Too many attempts" in answer["message"]  # passkeys from this address are paused
    assert any(line.startswith("FCB-SECURITY event=lockout kind=passkey ") for line in security_lines(caplog))
    assert all(SECURITY_LINE.match(line) for line in security_lines(caplog))
    client = Client()
    assert sign_in(client, user.email).status_code == 302  # the password still works
    assert client.get("/portal/account/").status_code == 200


def test_ten_refusals_for_one_known_account_pause_its_passkeys_and_leave_its_password_alone(user, device):
    for _ in range(10):
        sign_in_with(device, verified=False)
    _, response, answer = sign_in_with(device, counter=9)
    assert response.status_code == 429  # a good answer is refused while the pause lasts
    client = Client()
    assert sign_in(client, user.email).status_code == 302 and client.get("/portal/account/").status_code == 200


# --- the second step ----------------------------------------------------------------------------

def test_a_passkey_can_be_the_second_step_for_someone_who_typed_the_password(make_user):
    guarded, secret = guarded_user(make_user)
    setup = signed_in(guarded)
    setup.post("/accounts/two-step/", {"code": pyotp.TOTP(secret).now()})
    confirm(setup)
    device = add_passkey(setup, "Office phone")
    browser = signed_in(guarded)
    assert browser.get("/portal/account/").status_code == 302  # held at the code page
    page = browser.get("/accounts/two-step/").content.decode()
    assert "data-passkey-two-step" in page and "Use a passkey instead" in page
    _, answer = post_json(browser, URLS["two_step_options"])
    assert answer["ok"] and [c["id"] for c in answer["options"]["allowCredentials"]] == [device.id]
    response, answer = post_json(browser, URLS["two_step_verify"] + "?next=/portal/account/", {"credential": device.get(answer["options"], counter=1)})
    assert answer == {"ok": True, "redirect": "/portal/account/"} and browser.session["two_step_ok"] is True
    assert browser.get("/portal/account/").status_code == 200


def test_the_code_page_still_takes_the_six_digit_code_when_the_person_has_passkeys(make_user):
    guarded, secret = guarded_user(make_user)
    setup = signed_in(guarded)
    setup.post("/accounts/two-step/", {"code": pyotp.TOTP(secret).now()})
    confirm(setup)
    add_passkey(setup, "Office phone")
    guarded.refresh_from_db()
    guarded.two_step_last_counter = None  # the code typed above is spent; let this test type a fresh one
    guarded.save()
    browser = signed_in(guarded)
    response = browser.post("/accounts/two-step/", {"code": pyotp.TOTP(secret).now()})
    assert response.status_code == 302 and browser.session["two_step_ok"] is True
    assert browser.get("/portal/account/").status_code == 200


def test_a_passkey_that_fails_at_the_second_step_leaves_the_code_page_working(make_user):
    guarded, secret = guarded_user(make_user)
    setup = signed_in(guarded)
    setup.post("/accounts/two-step/", {"code": pyotp.TOTP(secret).now()})
    confirm(setup)
    device = add_passkey(setup, "Office phone")
    guarded.two_step_last_counter = None
    guarded.save()
    browser = signed_in(guarded)
    _, answer = post_json(browser, URLS["two_step_options"])
    response, answer = post_json(browser, URLS["two_step_verify"], {"credential": device.get(answer["options"], verified=False)})
    assert response.status_code == 400 and "six-digit code" in answer["message"] and not browser.session.get("two_step_ok")
    assert "_auth_user_id" in browser.session  # still signed in as far as the password goes, and not signed out
    assert browser.post("/accounts/two-step/", {"code": pyotp.TOTP(secret).now()}).status_code == 302
    assert browser.session["two_step_ok"] is True


def test_someone_elses_passkey_does_not_pass_the_second_step(make_user, user, device):
    guarded, secret = guarded_user(make_user)
    browser = signed_in(guarded)
    _, answer = post_json(browser, URLS["two_step_options"])
    assert answer["ok"] is False  # this person has no passkey of their own
    guarded_device = SoftAuthenticator()
    setup = signed_in(guarded)
    setup.post("/accounts/two-step/", {"code": pyotp.TOTP(secret).now()})
    confirm(setup)
    add_passkey(setup, "Office phone", device=guarded_device)
    guarded.two_step_last_counter = None
    guarded.save()
    browser = signed_in(guarded)
    _, answer = post_json(browser, URLS["two_step_options"])
    response, answer = post_json(browser, URLS["two_step_verify"], {"credential": device.get(answer["options"], counter=1)})  # the other person's key
    assert response.status_code == 400 and not browser.session.get("two_step_ok")
    assert AuditEvent.objects.filter(action="login_failed", changes__reason="other_user").count() == 1


def test_the_second_step_endpoints_do_nothing_for_someone_who_does_not_owe_a_code(user, device):
    client = signed_in(user)
    assert post_json(client, URLS["two_step_options"])[1]["ok"] is False
    assert post_json(Client(), URLS["two_step_options"])[1]["ok"] is False
