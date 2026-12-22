"""Passkeys: adding one (after a fresh confirmation), listing, removing, and the event that removes them all."""
import json
import time

import pyotp
import pytest
from django.core import mail
from django.test import Client

from core import events, passkeys
from core.models import AuditEvent, Passkey
from core.tests.helpers import sign_in
from core.tests.passkey_helpers import URLS, add_passkey, confirm, post_json, signed_in
from core.tests.soft_authenticator import ORIGIN, RP_ID, SoftAuthenticator


@pytest.fixture
def user(person):
    return person


@pytest.fixture
def browser(user):
    """A signed-in, confirmed browser."""
    client = signed_in(user)
    assert confirm(client).status_code == 302
    return client


# --- confirming it is you ---------------------------------------------------------------

def test_adding_a_passkey_needs_a_confirmation_in_the_last_ten_minutes(user):
    client = signed_in(user)
    page = client.get("/accounts/passkeys/add/")
    assert page.status_code == 302 and page.url.startswith("/accounts/confirm/?next=")
    response, answer = post_json(client, URLS["register_options"], {"name": "x"})
    assert response.status_code == 403 and not answer["ok"] and answer["redirect"].startswith("/accounts/confirm/")
    response, answer = post_json(client, URLS["register_verify"], {"credential": {}})
    assert response.status_code == 403


def test_the_right_password_opens_the_window_and_a_wrong_one_does_not(user):
    client = signed_in(user)
    wrong = confirm(client, "wrong-password-1")
    assert wrong.status_code == 200 and "did not match" in wrong.content.decode()
    assert client.get("/accounts/passkeys/add/").status_code == 302
    assert AuditEvent.objects.filter(action="login_failed", actor=user).count() == 1  # a wrong password here counts like any other
    assert confirm(client).status_code == 302
    assert client.get("/accounts/passkeys/add/").status_code == 200


def test_the_window_closes_after_ten_minutes(browser):
    assert browser.get("/accounts/passkeys/add/").status_code == 200
    now = time.time()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(time, "time", lambda: now + 10 * 60 + 5)
        assert browser.get("/accounts/passkeys/add/").status_code == 302
        response, _ = post_json(browser, URLS["register_options"], {"name": "x"})
        assert response.status_code == 403


def test_a_current_two_step_code_works_instead_of_the_password(make_user):
    secret = pyotp.random_base32()
    guarded = make_user("guard@test.example", "student")
    guarded.two_step_secret, guarded.two_step_enabled = secret, True
    guarded.save()
    client = signed_in(guarded)
    assert client.post("/accounts/two-step/", {"code": pyotp.TOTP(secret).now()}).status_code == 302
    assert client.post("/accounts/confirm/", {"code": "000000"}).status_code == 200  # a wrong code
    assert client.get("/accounts/passkeys/add/").status_code == 302
    now = int(time.time()) + 30  # the next step: the code just used for signing in cannot be used again
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(time, "time", lambda: now)
        assert client.post("/accounts/confirm/", {"code": pyotp.TOTP(secret).at(now)}).status_code == 302
        assert client.get("/accounts/passkeys/add/").status_code == 200


def test_someone_who_has_only_typed_the_password_cannot_add_a_passkey(make_user):
    """The code page lives under /accounts/, so the passkey pages check the second step themselves. A passkey counts as both steps."""
    guarded = make_user("guard@test.example", "student")
    guarded.two_step_secret, guarded.two_step_enabled = pyotp.random_base32(), True
    guarded.save()
    client = signed_in(guarded)  # password only: the code was not typed
    assert client.get("/accounts/confirm/").status_code == 302 and "/accounts/two-step/" in client.get("/accounts/confirm/").url
    assert client.get("/accounts/passkeys/add/").status_code == 302
    # The two-step middleware now holds back every page under /accounts/ except those needed to finish signing in, so the JSON
    # endpoint is refused before its own check (which still answers 403 as a second line of defence).
    response = client.post(URLS["register_options"], data='{"name": "x"}', content_type="application/json")
    assert response.status_code == 302 and "/accounts/two-step/" in response.url
    assert Passkey.objects.count() == 0


def test_the_json_endpoints_refuse_a_post_without_the_csrf_token(user):
    client = Client(enforce_csrf_checks=True)
    assert client.post(URLS["sign_in_options"], data="{}", content_type="application/json").status_code == 403


# --- adding a passkey --------------------------------------------------------------------

def test_the_options_name_this_site_require_user_verification_and_allow_any_kind_of_authenticator(browser, user):
    response, answer = post_json(browser, URLS["register_options"], {"name": "My iPhone"})
    options = answer["options"]
    assert options["rp"]["id"] == RP_ID == "localhost"
    assert options["user"]["name"] == user.email and options["user"]["id"] != user.email
    selection = options["authenticatorSelection"]
    assert selection["userVerification"] == "required" and selection["residentKey"] == "required"
    assert "authenticatorAttachment" not in selection  # a phone or a security key is allowed, not just the device's own
    assert options["attestation"] == "none" and {p["alg"] for p in options["pubKeyCredParams"]} >= {-7, -257}


def test_a_passkey_is_added_stored_audited_and_emailed(browser, user):
    device = add_passkey(browser, "My iPhone")
    row = Passkey.objects.get()
    assert row.user == user and row.name == "My iPhone" and row.credential_id == device.id
    assert row.sign_count == 0 and row.transports == ["internal"] and row.retired_at is None and row.last_used_at is None
    assert bytes(row.public_key) and row.user_handle
    event = AuditEvent.objects.get(action="passkey_added")
    assert event.actor == user and event.changes == {"name": "My iPhone"} and device.id not in json.dumps(event.changes)
    assert [m.to for m in mail.outbox] == [[user.email]] and "My iPhone" in mail.outbox[0].body and "passkey was added" in mail.outbox[0].subject
    assert '<span class="row-title">My iPhone</span>' in browser.get("/portal/account/").content.decode()


def test_an_empty_name_becomes_my_passkey(browser):
    add_passkey(browser, "   ")
    assert Passkey.objects.get().name == "My passkey"


def test_a_passkey_already_registered_is_excluded_and_a_retired_one_is_not(browser, user):
    first = add_passkey(browser, "One")
    _, answer = post_json(browser, URLS["register_options"], {"name": "Two"})
    assert [item["id"] for item in answer["options"]["excludeCredentials"]] == [first.id]
    passkeys.retire(Passkey.objects.get(), by=user)
    _, answer = post_json(browser, URLS["register_options"], {"name": "Two"})
    assert answer["options"]["excludeCredentials"] == []


def test_every_passkey_of_one_person_shares_one_user_handle(browser):
    add_passkey(browser, "One")
    add_passkey(browser, "Two")
    assert len({row.user_handle for row in Passkey.objects.all()}) == 1


def test_the_same_credential_cannot_be_added_twice(browser):
    device = add_passkey(browser, "One")
    _, answer = post_json(browser, URLS["register_options"], {"name": "Again"})
    response, answer = post_json(browser, URLS["register_verify"], {"credential": device.create(answer["options"])})
    assert response.status_code == 400 and "already added" in answer["message"] and Passkey.objects.count() == 1


@pytest.mark.parametrize("breakage", [
    {"origin": "https://evil.example"},
    {"rp_id": "evil.example"},
    {"verified": False},
    {"challenge": "AAAA"},
], ids=["wrong origin", "wrong relying party", "no user verification", "wrong challenge"])
def test_a_registration_answer_that_does_not_check_out_is_refused_and_nothing_is_stored(browser, breakage):
    _, answer = post_json(browser, URLS["register_options"], {"name": "x"})
    response, answer = post_json(browser, URLS["register_verify"], {"credential": SoftAuthenticator().create(answer["options"], **breakage)})
    assert response.status_code == 400 and not answer["ok"] and answer["message"]
    assert Passkey.objects.count() == 0 and not AuditEvent.objects.filter(action="passkey_added").exists()


def test_a_challenge_works_once_and_expires_after_five_minutes(browser):
    device = SoftAuthenticator()
    _, answer = post_json(browser, URLS["register_options"], {"name": "x"})
    credential = device.create(answer["options"])
    assert post_json(browser, URLS["register_verify"], {"credential": credential})[0].status_code == 200
    again = post_json(browser, URLS["register_verify"], {"credential": credential})
    assert again[0].status_code == 400  # the challenge is gone
    _, answer = post_json(browser, URLS["register_options"], {"name": "late"})
    now = time.time()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(time, "time", lambda: now + 5 * 60 + 5)
        late = post_json(browser, URLS["register_verify"], {"credential": SoftAuthenticator().create(answer["options"])})
    assert late[0].status_code == 400 and "too long" in late[1]["message"]


def test_the_relying_party_id_and_the_origin_can_be_set(browser, settings):
    settings.WEBAUTHN_RP_ID, settings.WEBAUTHN_ORIGIN = "portal.example.org", "https://portal.example.org"
    _, answer = post_json(browser, URLS["register_options"], {"name": "x"})
    assert answer["options"]["rp"]["id"] == "portal.example.org"
    device = SoftAuthenticator(origin="https://portal.example.org", rp_id="portal.example.org")
    assert post_json(browser, URLS["register_verify"], {"credential": device.create(answer["options"])})[0].status_code == 200
    settings.WEBAUTHN_RP_ID = settings.WEBAUTHN_ORIGIN = ""
    settings.SITE_URL = "https://campus.example.edu:8443"
    assert (passkeys.rp_id(), passkeys.origin()) == ("campus.example.edu", "https://campus.example.edu:8443")


def test_at_most_ten_passkeys_can_be_active(browser, user):
    for number in range(passkeys.MAX_ACTIVE):
        add_passkey(browser, f"Key {number}")
    response, answer = post_json(browser, URLS["register_options"], {"name": "eleven"})
    assert response.status_code == 400 and "up to 10" in answer["message"]


def test_malformed_requests_are_refused_politely(browser):
    assert browser.post(URLS["register_options"], data="not json", content_type="application/json").status_code == 400
    assert post_json(browser, URLS["register_verify"], {"credential": "text"})[0].status_code == 400
    assert browser.get(URLS["register_options"]).status_code == 405


# --- removing a passkey ------------------------------------------------------------------

def test_remove_retires_the_passkey_keeps_the_row_audits_and_emails(browser, user):
    add_passkey(browser, "Old laptop")
    row = Passkey.objects.get()
    mail.outbox.clear()
    response = browser.post(f"/accounts/passkeys/{row.pk}/remove/")
    assert response.status_code == 302 and response.url == "/portal/account/"
    row.refresh_from_db()
    assert row.retired_at is not None and Passkey.objects.count() == 1  # the row stays
    assert AuditEvent.objects.filter(action="passkey_removed", actor=user).count() == 1
    assert [m.to for m in mail.outbox] == [[user.email]] and "removed" in mail.outbox[0].subject
    assert '<span class="row-title">Old laptop</span>' not in browser.get("/portal/account/").content.decode()
    assert browser.post(f"/accounts/passkeys/{row.pk}/remove/").status_code == 404  # already removed


def test_nobody_can_remove_someone_elses_passkey(browser, make_user):
    add_passkey(browser, "Mine")
    row = Passkey.objects.get()
    other = Client()
    make_user("other@test.example", "student")
    sign_in(other, "other@test.example")
    assert other.post(f"/accounts/passkeys/{row.pk}/remove/").status_code == 404
    row.refresh_from_db()
    assert row.retired_at is None


def test_my_account_lists_the_passkeys_with_full_dates(browser):
    add_passkey(browser, "Desk key")
    text = browser.get("/portal/account/").content.decode()
    assert "Desk key" in text and "Not used yet" in text and "Added " in text and "202" in text


# --- the event from a two-step reset ----------------------------------------------------------

def test_a_two_step_reset_retires_every_passkey_of_that_person_and_only_theirs(browser, user, make_user, django_capture_on_commit_callbacks):
    add_passkey(browser, "One")
    add_passkey(browser, "Two")
    bystander = make_user("other@test.example", "student")
    other = signed_in(bystander)
    confirm(other)
    add_passkey(other, "Theirs")
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        events.publish("account.two_step_reset", user_id=user.pk)
    assert Passkey.objects.filter(user=user, retired_at__isnull=True).count() == 0 and Passkey.objects.filter(user=user).count() == 2
    assert Passkey.objects.get(user=bystander).retired_at is None
    assert AuditEvent.objects.filter(action="passkey_removed", changes__reason="two-step reset").count() == 2
    assert len(mail.outbox) == 1 and "One" in mail.outbox[0].body and "Two" in mail.outbox[0].body
    with django_capture_on_commit_callbacks(execute=True):
        events.publish("account.two_step_reset", user_id=user.pk)  # twice is harmless
    assert AuditEvent.objects.filter(action="passkey_removed").count() == 2 and len(mail.outbox) == 1


def test_the_reset_event_with_an_unknown_person_changes_nothing(db, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        events.publish("account.two_step_reset", user_id=999999)
        events.publish("account.two_step_reset")
    assert Passkey.objects.count() == 0 and AuditEvent.objects.filter(action="passkey_removed").count() == 0


def test_an_event_nobody_subscribes_to_is_harmless(db, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        events.publish("account.something_else", user_id=1)
