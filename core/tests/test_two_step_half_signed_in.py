"""Someone who has typed only the password cannot do anything but finish signing in."""
import pyotp
import pytest
from django.test import Client
from django.urls import get_resolver

from core.middleware import TwoStepMiddleware
from core.tests.helpers import sign_in


@pytest.fixture
def guarded(make_user):
    user = make_user("half@test.example", "student", first_name="Hal")
    user.two_step_secret, user.two_step_enabled = pyotp.random_base32(), True
    user.save()
    return user


@pytest.fixture
def half(guarded):
    """A browser that has typed the password and is waiting at the code page."""
    client = Client()
    assert sign_in(client, guarded.email).status_code == 302
    return client


def test_the_password_alone_cannot_turn_two_step_off(half, guarded):
    response = half.post("/accounts/two-step/off/")
    assert response.status_code == 302 and "/accounts/two-step/" in response["Location"]
    guarded.refresh_from_db()
    assert guarded.two_step_enabled and guarded.two_step_secret


def test_the_password_alone_cannot_set_up_another_authenticator(half, guarded):
    secret = guarded.two_step_secret
    response = half.get("/accounts/two-step/setup/")
    assert response.status_code == 302 and "/accounts/two-step/" in response["Location"]
    half.post("/accounts/two-step/setup/", {"code": "000000"})
    guarded.refresh_from_db()
    assert guarded.two_step_secret == secret


def test_the_password_alone_cannot_change_the_password(half, guarded):
    old_hash = guarded.password
    response = half.post("/accounts/password/", {"old_password": "x", "new_password1": "Another-pass-2026!", "new_password2": "Another-pass-2026!"})
    assert response.status_code == 302 and "/accounts/two-step/" in response["Location"]
    guarded.refresh_from_db()
    assert guarded.password == old_hash


def test_the_password_alone_cannot_end_the_owners_other_sessions(half, guarded):
    owner = Client()
    owner.force_login(guarded)
    session = owner.session
    session["two_step_ok"] = True
    session.save()
    assert half.post("/accounts/sessions/end-others/").status_code == 302
    assert owner.get("/portal/account/").status_code == 200  # the owner is still signed in


def test_the_pages_needed_to_finish_signing_in_still_open(half):
    assert half.get("/accounts/two-step/").status_code == 200
    assert half.get("/accounts/two-step/recovery/").status_code == 200
    assert half.get("/accounts/two-step/lost/").status_code == 200
    assert half.post("/accounts/logout/").status_code == 302


def test_every_other_page_under_accounts_is_held_back_by_default(half):
    """Walk every address under /accounts/ that takes no argument: each is either on the allowed list or sends the person to the code page."""
    paths = []
    for pattern in get_resolver().url_patterns:
        text = str(pattern.pattern)
        if text.startswith("accounts/") and "<" not in text:
            paths.append("/" + text)
        for inner in getattr(pattern, "url_patterns", []):
            joined = text + str(inner.pattern)
            if joined.startswith("accounts/") and "<" not in joined:
                paths.append("/" + joined)
    assert "/accounts/two-step/off/" in paths  # the walk really finds the pages
    for path in sorted(set(paths)):
        if path in TwoStepMiddleware.STEP_PAGES or path.startswith(TwoStepMiddleware.STEP_PREFIXES):
            continue
        for response in (half.get(path), half.post(path)):
            assert response.status_code == 302 and "/accounts/two-step/" in response["Location"], path


def test_after_the_code_the_same_pages_work(guarded):
    client = Client()
    client.force_login(guarded)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    assert client.get("/accounts/password/").status_code == 200


def test_the_password_reset_link_uses_the_site_address_not_the_host_header(make_user, settings, mailoutbox):
    settings.SITE_URL = "https://campus.example.test"
    settings.ALLOWED_HOSTS = ["*"]  # the forged Host must reach the view for the test to mean anything
    make_user("reset@test.example", "student")
    Client().post("/accounts/password-reset/", {"email": "reset@test.example"}, HTTP_HOST="evil.example")
    body = " ".join(mail.body for mail in mailoutbox)
    assert body, "the reset email was not sent"
    assert "https://campus.example.test/accounts/password-reset/" in body and "evil.example" not in body
