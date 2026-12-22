"""A live one-time link must not reach the access log through a Referer header.

The welcome, confirm-email and password-reset pages are shown AT the address that carries the secret. With the site's usual `Referrer-Policy: same-origin` every
style sheet, script and picture such a page loads sends `Referer: https://<site>/accounts/welcome/<uid>/<token>/`, and Caddy's access log (kept 200 days) wrote
request headers. Now the pages send `Referrer-Policy: strict-origin` (only the site's own address), and the Caddyfile redacts the Referer header as well as the address.
"""
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.core import mail
from django.test import Client
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core import email_change
from core.models import User
from core.security import TOKEN_PAGES, carries_link_secret
from core.tokens import invite_tokens

from .account_cast import build_cast, links_in, path_of

NEW = "pat.new@elsewhere.example"
ROOT = Path(settings.BASE_DIR)


@pytest.fixture
def newcomer(db):
    return User.objects.create_user(email="new@test.example", first_name="Nia")


@pytest.fixture
def cast(make_user):
    return build_cast(make_user)


def welcome_path(user, token=None):
    return f"/accounts/welcome/{urlsafe_base64_encode(force_bytes(user.pk))}/{token or invite_tokens.make_token(user)}/"


def policy(response):
    return response["Referrer-Policy"]


def test_a_good_welcome_link_is_shown_without_its_address(client, newcomer):
    response = client.get(welcome_path(newcomer))
    assert response.status_code == 200 and policy(response) == "strict-origin"


def test_a_welcome_link_that_does_not_work_is_shown_without_its_address_too(client, newcomer):
    response = client.get(welcome_path(newcomer, "not-a-real-token"))
    assert response.status_code == 400 and policy(response) == "strict-origin"


def test_the_page_after_the_password_is_chosen_is_not_the_token_page_and_keeps_the_sites_policy(client, newcomer):
    response = client.post(welcome_path(newcomer), {"new_password1": "A-long-new-password-2026", "new_password2": "A-long-new-password-2026"})
    assert response.status_code == 302 and policy(response) == "strict-origin"  # the answer to the form is still on the token address
    assert policy(client.get("/accounts/login/")) == "same-origin"


def test_a_password_reset_link_is_answered_without_its_address(client, newcomer):
    from django.contrib.auth.tokens import default_token_generator

    newcomer.set_password("An-old-password-2026")
    newcomer.save()
    uid = urlsafe_base64_encode(force_bytes(newcomer.pk))
    good = client.get(f"/accounts/password-reset/{uid}/{default_token_generator.make_token(newcomer)}/")
    assert good.status_code == 302 and policy(good) == "strict-origin"  # Django moves the token into the session and redirects to an address without it
    assert "/set-password/" in good["Location"]
    bad = client.get(f"/accounts/password-reset/{uid}/not-a-real-token/")
    assert policy(bad) == "strict-origin"
    form = client.get(good["Location"])
    assert form.status_code == 200 and policy(form) == "strict-origin"


def test_a_confirm_email_link_is_shown_without_its_address(cast, client):
    asked = email_change.request_change(cast.person, NEW, cast.office, "Her old college address stopped working")
    mail.outbox.clear()
    email_change.decide(cast.dean, asked, True)
    link = links_in([m for m in mail.outbox if m.to == [NEW]][0].body)[0]
    page = client.get(path_of(link))
    assert page.status_code == 200 and policy(page) == "strict-origin"
    assert policy(client.get(path_of(link).rsplit("/", 2)[0] + "/not-a-real-token/")) == "strict-origin"


def submit_as_a_browser(path, data):
    """Open the page and send its form the way a browser does, with the CSRF check on: the Origin header is "null" when the page's policy is
    `no-referrer` (the rule of the Fetch standard), otherwise the site's own address. Django's usual test client sends no Origin and skips the check."""
    browser = Client(enforce_csrf_checks=True)
    page = browser.get(path, follow=True)
    address = page.redirect_chain[-1][0] if page.redirect_chain else path
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()).group(1)
    origin = "null" if policy(page) == "no-referrer" else "http://testserver"
    return browser.post(address, {**data, "csrfmiddlewaretoken": token}, headers={"origin": origin})


def test_the_forms_on_these_pages_can_be_submitted_from_a_browser(cast, newcomer):
    """With `no-referrer` every one of them answers 403, because the browser then sends `Origin: null`."""
    from django.contrib.auth.tokens import default_token_generator

    chosen = {"new_password1": "A-long-new-password-2026", "new_password2": "A-long-new-password-2026"}
    assert submit_as_a_browser(welcome_path(newcomer), chosen).status_code == 302
    newcomer.refresh_from_db()
    assert newcomer.check_password("A-long-new-password-2026")

    assert submit_as_a_browser("/accounts/password-reset/", {"email": newcomer.email}).status_code == 302
    uid = urlsafe_base64_encode(force_bytes(newcomer.pk))
    chosen = {"new_password1": "Another-long-one-2026", "new_password2": "Another-long-one-2026"}
    assert submit_as_a_browser(f"/accounts/password-reset/{uid}/{default_token_generator.make_token(newcomer)}/", chosen).status_code == 302
    newcomer.refresh_from_db()
    assert newcomer.check_password("Another-long-one-2026")

    asked = email_change.request_change(cast.person, NEW, cast.office, "Her old college address stopped working")
    mail.outbox.clear()
    email_change.decide(cast.dean, asked, True)
    link = links_in([m for m in mail.outbox if m.to == [NEW]][0].body)[0]
    assert submit_as_a_browser(path_of(link), {}).status_code != 403


@pytest.mark.parametrize("path", ["/accounts/login/", "/", "/accounts/two-step/", "/portal/", "/research/phd/", "/accounts/passkeys/add/"])
def test_every_other_page_keeps_the_sites_referrer_policy(client, db, path):
    response = client.get(path)
    assert response.get("Referrer-Policy") != "strict-origin", path


@pytest.mark.parametrize("path, expected", [
    ("/accounts/welcome/Mjk/abc-123/", True),
    ("/accounts/confirm-email/6f1c3a52-0000-0000-0000-000000000000/abc/", True),
    ("/accounts/password-reset/Mjk/abc-123/", True),
    ("/accounts/password-reset/Mjk/set-password/", True),
    ("/accounts/login/", False),
    ("/accounts/welcomeback/", False),
    ("/portal/accounts/welcome/", False),
    ("/", False),
])
def test_the_pages_that_carry_a_link_secret_are_named_by_their_address(path, expected):
    assert carries_link_secret(path) is expected
    assert all(prefix.startswith("/accounts/") and prefix.endswith("/") for prefix in TOKEN_PAGES)


# --- the Caddyfile ----------------------------------------------------------------------------------------------------------

def caddy():
    return (ROOT / "docker" / "Caddyfile").read_text(encoding="utf-8")


def test_the_access_log_redacts_the_referer_header_like_the_address():
    text = caddy()
    log = text[text.index("format filter {"):]
    uri = re.search(r'request>uri regexp "([^"]+)" "([^"]+)"', log)
    referer = re.search(r'request>headers>Referer regexp "([^"]+)" "([^"]+)"', log)
    assert uri and referer and uri.groups() == referer.groups()  # the same pattern and replacement: one list of secret addresses
    pattern = re.compile(referer.group(1))
    shown = pattern.sub(referer.group(2).replace("${1}", r"\1").replace("${2}", r"\2"), "https://fcb.example/accounts/welcome/Mjk/3x4-abc123def/")
    assert "abc123def" not in shown and shown.endswith("/accounts/welcome/REDACTED")


def test_caddy_sends_only_the_site_address_for_the_token_pages_after_the_sites_own_policy():
    text = caddy()
    assert re.search(r"@token_pages path /accounts/welcome/\* /accounts/confirm-email/\* /accounts/password-reset/\*", text)
    assert 'header @token_pages Referrer-Policy "strict-origin"' in text
    assert text.index('Referrer-Policy "same-origin"') < text.index('header @token_pages Referrer-Policy "strict-origin"')
