"""Passkeys are always optional: nobody is required or nagged to add one, and the password and the code work for everyone.

Many people use older computers and phones that cannot use passkeys. These tests keep it that way: every role signs in and works
with no passkey, the pages work with JavaScript off (the passkey buttons start hidden), and a passkey that fails points back to the password.
"""
import re
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.test import Client

from core.models import Notification, Passkey
from core.tests.passkey_helpers import URLS, add_passkey, confirm, post_json, signed_in
from core.tests.soft_authenticator import SoftAuthenticator

ROLES = ["student", "office_bearer", "class_rep", "faculty", "programme_coordinator", "phd_coordinator", "faculty_advisor",
         "office_staff", "dean", "website_editor", "super_admin", "grievance_committee", "ethics_committee"]
QUIET_LINE = "This browser cannot use passkeys. You can keep signing in with your password and code."
SCRIPT = Path(django_settings.BASE_DIR) / "ui" / "static" / "ui" / "js" / "passkeys.js"


def person_with(make_user, structure, role):
    """An account with `role` (a programme coordinator needs a programme to look after)."""
    scope = {role: ("programme", structure["programme"].pk)} if role == "programme_coordinator" else None
    return make_user(f"{role}@test.example", role, scope=scope)


def finish_two_step_setup(client):
    """Turn on two-step sign-in the way a person told to do so would, with an authenticator app."""
    import pyotp

    client.get("/accounts/two-step/setup/")
    secret = client.session["two_step_pending"]
    done = client.post("/accounts/two-step/setup/", {"code": pyotp.TOTP(secret).now()})
    assert done.status_code == 200 and len(done.context["codes"]) == 10  # turning two-step on shows the ten recovery codes once


def test_the_role_list_in_this_file_is_a_real_one(roles):
    assert set(ROLES) <= set(roles)


@pytest.mark.parametrize("role", ROLES)
def test_every_role_works_with_a_password_and_no_passkey(role, make_user, structure, settings):
    settings.FCB = {**settings.FCB, "REQUIRE_TWO_STEP_FOR_STAFF": False}
    client = signed_in(person_with(make_user, structure, role))
    assert client.get("/portal/account/").status_code == 200
    assert Passkey.objects.count() == 0 and not Notification.objects.filter(title__icontains="passkey").exists()


@pytest.mark.parametrize("role", ROLES)
def test_even_when_staff_must_use_two_step_the_authenticator_app_is_enough_and_no_passkey_is_asked_for(role, make_user, structure, settings):
    settings.FCB = {**settings.FCB, "REQUIRE_TWO_STEP_FOR_STAFF": True}
    client = signed_in(person_with(make_user, structure, role))
    first = client.get("/portal/account/")
    assert first.status_code in (200, 302)
    if first.status_code == 302:
        assert first.url == "/accounts/two-step/setup/"  # the code from an app, never a passkey
        finish_two_step_setup(client)
    assert client.get("/portal/account/").status_code == 200
    assert Passkey.objects.count() == 0


def test_nothing_nags_a_person_to_add_a_passkey(make_user):
    client = signed_in(make_user("dean@test.example", "dean"))
    for url in ("/portal/", "/portal/office/", "/portal/notifications/"):
        response = client.get(url, follow=True)
        assert response.status_code == 200 and "passkey" not in response.content.decode().lower(), url
    account = client.get("/portal/account/").content.decode()
    assert "You never need one" in account and "callout" not in account.split('id="passkeys"')[1].split("</section>")[0]


def test_the_sign_in_page_works_when_the_passkey_script_never_loads(person):
    client = Client()
    page = client.get("/accounts/login/").content.decode()
    assert re.search(r"<button[^>]*data-passkey-button hidden", page)  # hidden until a script has checked the browser
    assert re.search(r'<script src="[^"]*passkeys\.js[^"]*" defer>', page)
    assert 'method="post"' in page and 'name="password"' in page and "Sign in</button>" in page
    assert "data-passkey-status hidden" in page and "Sign in with Google" not in page  # nothing else needs a script
    assert client.post("/accounts/login/", {"username": person.email, "password": "fcb-test-2026"}).status_code == 302
    assert client.get("/portal/account/").status_code == 200


def test_the_code_page_works_without_the_script_and_takes_the_six_digit_code_when_there_are_passkeys(make_user):
    import pyotp

    guarded = make_user("guard@test.example", "student")
    guarded.two_step_secret, guarded.two_step_enabled = pyotp.random_base32(), True
    guarded.save()
    plain = signed_in(guarded)
    page = plain.get("/accounts/two-step/").content.decode()
    assert "passkeys.js" not in page and "Use a passkey instead" not in page and 'name="code"' in page  # no passkey, no passkey script
    other = Client()
    other.post("/accounts/login/", {"username": guarded.email, "password": "fcb-test-2026"})
    other.post("/accounts/two-step/", {"code": pyotp.TOTP(guarded.two_step_secret).now()})
    confirm(other)
    add_passkey(other, "Phone")
    guarded.two_step_last_counter = None
    guarded.save()
    again = signed_in(guarded)
    page = again.get("/accounts/two-step/").content.decode()
    assert re.search(r"<button[^>]*data-passkey-button hidden", page) and 'name="code"' in page and "Verify</button>" in page
    assert again.post("/accounts/two-step/", {"code": pyotp.TOTP(guarded.two_step_secret).now()}).status_code == 302
    assert again.session["two_step_ok"] is True


def test_my_account_hides_the_add_button_until_a_script_has_checked_and_has_the_quiet_line_ready(person):
    page = signed_in(person).get("/portal/account/").content.decode()
    assert re.search(r"<a[^>]*data-passkey-add hidden", page)
    assert re.search(r"<p[^>]*data-passkey-unsupported hidden[^>]*>" + re.escape(QUIET_LINE), page)
    assert f"<noscript><p class=\"muted small\">{QUIET_LINE}</p></noscript>" in page  # JavaScript off


def test_the_add_page_hides_its_form_until_a_script_has_checked_and_shows_the_quiet_line_when_it_cannot(person):
    client = signed_in(person)
    confirm(client)
    page = client.get("/accounts/passkeys/add/").content.decode()
    assert re.search(r"<form[^>]*data-passkey-form hidden", page) and QUIET_LINE in page
    assert "data-passkey-has-platform hidden" in page and "data-passkey-no-platform hidden" in page


def test_the_script_checks_the_browser_before_showing_anything():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "window.PublicKeyCredential" in text and "isUserVerifyingPlatformAuthenticatorAvailable" in text
    assert "data-passkey-unsupported" in text and "hidden" in text
    assert "javascript:" not in text and "eval(" not in text and "innerHTML" not in text  # content security policy, and no markup from data


def test_a_phone_or_a_security_key_is_allowed_but_the_person_must_still_be_verified(person):
    client = signed_in(person)
    confirm(client)
    _, answer = post_json(client, URLS["register_options"], {"name": "x"})
    selection = answer["options"]["authenticatorSelection"]
    assert "authenticatorAttachment" not in selection and selection["userVerification"] == "required"


def test_a_passkey_that_fails_points_back_to_the_password_and_changes_nothing(person):
    client = Client()
    _, answer = post_json(client, URLS["sign_in_options"])
    response, answer = post_json(client, URLS["sign_in_verify"], {"credential": SoftAuthenticator().get(answer["options"])})
    assert response.status_code == 400 and "email and password" in answer["message"] and "Nothing was changed" in answer["message"]
    assert Client().post("/accounts/login/", {"username": person.email, "password": "fcb-test-2026"}).status_code == 302
