"""Sign in with Google: only for existing, active accounts with a verified university address; the first step only; no network."""
import base64
import hashlib
import logging

import pyotp
import pytest
from django.test import Client

from core import google_signin
from core.models import AuditEvent, User
from core.tests.fake_google import AUTH_URL, CLIENT_ID, CLIENT_SECRET, DOMAINS, TOKEN_URL, FakeGoogle, begin, finish, signing_key
from core.tests.helpers import PASSWORD, fail_sign_in, security_lines
from core.tests.passkey_helpers import SECURITY_LINE

NO_ACCOUNT = "There is no account for this address. Ask the department office for an invitation."


@pytest.fixture(autouse=True)
def forget_clients():
    google_signin.forget_clients()
    yield
    google_signin.forget_clients()


@pytest.fixture
def configured(db, settings):
    settings.GOOGLE_OIDC_CLIENT_ID, settings.GOOGLE_OIDC_CLIENT_SECRET, settings.GOOGLE_ALLOWED_DOMAINS = CLIENT_ID, CLIENT_SECRET, list(DOMAINS)


@pytest.fixture
def google(configured, monkeypatch):
    return FakeGoogle(monkeypatch)


@pytest.fixture
def asha(make_user):
    return make_user("asha.rao@du.ac.in", "student", first_name="Asha")


def refused(response, status=403):
    assert response.status_code == status and "_auth_user_id" not in response.wsgi_request.session
    return response.content.decode()


# --- off unless configured ---------------------------------------------------------------------------

@pytest.mark.parametrize("client_id, secret, domains", [("", "", []), ("", CLIENT_SECRET, DOMAINS), (CLIENT_ID, CLIENT_SECRET, []), (CLIENT_ID, "", DOMAINS)],
                         ids=["nothing set", "no client id", "no allowed domains", "no secret"])
def test_without_the_settings_the_button_is_missing_and_both_addresses_answer_not_found(client, db, settings, client_id, secret, domains):
    settings.GOOGLE_OIDC_CLIENT_ID, settings.GOOGLE_OIDC_CLIENT_SECRET, settings.GOOGLE_ALLOWED_DOMAINS = client_id, secret, domains
    assert "Sign in with Google" not in client.get("/accounts/login/").content.decode()
    assert client.get("/accounts/google/").status_code == 404
    assert client.get("/accounts/google/callback/", {"code": "x", "state": "y"}).status_code == 404


def test_configured_the_sign_in_page_has_a_plain_link_and_loads_nothing_from_google(client, configured):
    response = client.get("/accounts/login/?next=/portal/account/")
    page = response.content.decode()
    assert 'href="/accounts/google/?next=/portal/account/"' in page and "Sign in with Google" in page
    assert "googleusercontent" not in page and "gsi/client" not in page and "accounts.google.com" not in page.replace("/accounts/google/", "")
    policy = response["Content-Security-Policy"]  # a link, not a form: the policy needs no change
    assert "google" not in policy and "form-action 'self'" in policy and "connect-src 'self'" in policy


# --- starting ---------------------------------------------------------------------------------------

def test_the_start_sends_state_nonce_and_a_pkce_challenge_for_this_site(client, google, settings):
    params = begin(client)
    assert params["client_id"] == CLIENT_ID and params["response_type"] == "code" and params["scope"] == "openid email"
    assert params["redirect_uri"] == f"{settings.SITE_URL}/accounts/google/callback/"
    assert params["state"] and params["nonce"] and params["code_challenge"] and params["code_challenge_method"] == "S256"
    assert params["hd"] == "*" and params["prompt"] == "select_account"  # two allowed domains: any Workspace account, only a hint
    assert [call["url"] for call in google.calls] == ["https://accounts.google.com/.well-known/openid-configuration"]


def test_one_allowed_domain_is_passed_to_google_as_a_hint(client, google, settings):
    settings.GOOGLE_ALLOWED_DOMAINS = ["du.ac.in"]
    assert begin(client)["hd"] == "du.ac.in"


def test_a_google_that_cannot_be_reached_gives_a_plain_page_not_an_error(client, google):
    google.down = True
    response = client.get("/accounts/google/")
    assert response.status_code == 503 and "could not be reached" in response.content.decode() and "sign in with your password" in response.content.decode()


def test_the_calls_to_google_have_a_time_limit(client, asha, google):
    params = begin(client)
    finish(client, google, params)
    assert all(call.get("timeout") == google_signin.TIMEOUT_SECONDS for call in google.calls)


# --- success -------------------------------------------------------------------------------------------

def test_an_existing_active_account_signs_in_and_the_sign_in_is_audited_with_the_method(client, asha, google):
    params = begin(client)
    response = finish(client, google, params)
    assert response.status_code == 302 and response.url == "/portal/"
    assert int(client.session["_auth_user_id"]) == asha.pk and client.session["two_step_ok"] is True
    event = AuditEvent.objects.get(action="login", actor=asha)
    assert event.changes["method"] == "google" and "agent" in event.changes
    assert User.objects.count() == 1 and client.get("/portal/account/").status_code == 200


def test_the_code_and_the_pkce_proof_sent_to_google_belong_together(client, asha, google):
    params = begin(client)
    finish(client, google, params)
    sent = google.token_request()
    assert sent["code"] == "auth-code" and sent["grant_type"] == "authorization_code" and sent["redirect_uri"] == params["redirect_uri"]
    proof = base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"].encode()).digest()).rstrip(b"=").decode()
    assert proof == params["code_challenge"]
    assert [call["url"] for call in google.calls].count(TOKEN_URL) == 1


def test_the_email_matches_whatever_its_capital_letters(client, asha, google):
    response = finish(client, google, begin(client), email="Asha.Rao@DU.AC.IN", hd="DU.ac.in")
    assert response.status_code == 302 and int(client.session["_auth_user_id"]) == asha.pk


def test_an_address_in_the_second_allowed_domain_works(client, make_user, google):
    person = make_user("asha.k@commerce.du.ac.in", "office_staff")
    response = finish(client, google, begin(client), email="asha.k@commerce.du.ac.in", hd="commerce.du.ac.in")
    assert response.status_code == 302 and int(client.session["_auth_user_id"]) == person.pk


def test_next_is_followed_inside_this_site_and_ignored_outside_it(configured, asha, monkeypatch):
    google = FakeGoogle(monkeypatch)
    inside = Client()
    assert finish(inside, google, begin(inside, "/portal/account/")).url == "/portal/account/"
    outside = Client()
    assert finish(outside, google, begin(outside, "https://evil.example/x")).url != "https://evil.example/x"


def test_a_destination_left_over_from_an_unfinished_try_is_not_reused(configured, asha, monkeypatch):
    google = FakeGoogle(monkeypatch)
    browser = Client()
    begin(browser, "/portal/account/")  # the person went to Google and came back without finishing
    assert finish(browser, google, begin(browser)).url == "/portal/"


def test_google_is_only_the_first_step_staff_still_enter_their_code(client, make_user, google):
    secret = pyotp.random_base32()
    staff = make_user("asha.rao@du.ac.in", "office_staff")
    staff.two_step_secret, staff.two_step_enabled = secret, True
    staff.save()
    response = finish(client, google, begin(client, "/portal/account/"))
    assert response.status_code == 302 and response.url == "/accounts/two-step/?next=/portal/account/"
    assert client.session["two_step_ok"] is False and client.get("/portal/account/").status_code == 302
    assert client.post("/accounts/two-step/", {"code": pyotp.TOTP(secret).now()}).status_code == 302
    assert client.get("/portal/account/").status_code == 200


# --- what is refused -----------------------------------------------------------------------------------------

def test_an_email_outside_the_allowed_domains_is_refused_even_with_a_university_hd(client, asha, google, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    page = refused(finish(client, google, begin(client), email="asha.rao@gmail.com"))
    assert "not a university Google account" in page
    assert AuditEvent.objects.get(action="login_failed").changes == {"method": "google", "reason": "email_domain"}
    assert "FCB-SECURITY event=auth_failure kind=google ip=127.0.0.1 account=a***@gmail.com" in security_lines(caplog)


@pytest.mark.parametrize("hd, reason", [("gmail.com", "hd"), ("evil.example", "hd"), (None, "hd"), ("sub.du.ac.in", "hd")], ids=["gmail", "other workspace", "no hd (personal account)", "sub-domain"])
def test_a_hosted_domain_outside_the_allowed_ones_is_refused_even_with_a_university_email(client, asha, google, hd, reason):
    page = refused(finish(client, google, begin(client), hd=hd))
    assert "not a university Google account" in page
    assert AuditEvent.objects.get(action="login_failed").changes["reason"] == reason


def test_a_look_alike_email_domain_is_refused(client, asha, google):
    refused(finish(client, google, begin(client), email="asha.rao@evil-du.ac.in", hd="du.ac.in"))
    second = Client()
    refused(finish(second, google, begin(second), email="asha.rao@sub.du.ac.in", hd="du.ac.in"))


@pytest.mark.parametrize("verified", [False, None, "false", "no"])
def test_an_unverified_email_is_refused(client, asha, google, verified):
    page = refused(finish(client, google, begin(client), email_verified=verified))
    assert "not verified" in page
    assert AuditEvent.objects.get(action="login_failed").changes["reason"] == "unverified"


def test_an_email_that_has_no_account_is_refused_and_no_account_is_made(client, asha, google):
    page = refused(finish(client, google, begin(client), email="stranger@du.ac.in"))
    assert NO_ACCOUNT in page and User.objects.count() == 1 and not User.objects.filter(email="stranger@du.ac.in").exists()
    assert AuditEvent.objects.get(action="login_failed").changes["reason"] == "no_account"


def test_an_inactive_account_gets_the_same_answer_as_an_unknown_one(client, asha, google):
    asha.is_active = False
    asha.save()
    assert NO_ACCOUNT in refused(finish(client, google, begin(client)))


def test_guessing_the_password_does_not_lock_the_owner_out_of_google(client, asha, google):
    """The lock after ten wrong passwords is on password guessing. Anyone can type a stranger's email, so it must not shut the owner out of
    a way in that needs a proof of identity. A locked ADDRESS still stops Google (see the address tests)."""
    fail_sign_in(Client(), asha.email, 10)
    response = finish(client, google, begin(client))
    assert response.status_code == 302 and "_auth_user_id" in client.session


@pytest.mark.parametrize("claims", [
    {"nonce": "not-the-one-we-sent"}, {"aud": "somebody-elses-client"}, {"iss": "https://evil.example"}, {"exp": 1_000_000_000},
    {"nonce": None}, {"sub": None},
], ids=["wrong nonce", "wrong audience", "wrong issuer", "expired", "no nonce", "no subject"])
def test_an_id_token_that_does_not_check_out_is_refused(client, asha, google, claims, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    refused(finish(client, google, begin(client), **claims), 400)
    assert "FCB-SECURITY event=auth_failure kind=google ip=127.0.0.1 account=-" in security_lines(caplog)
    assert AuditEvent.objects.get(action="login_failed").changes["method"] == "google"


def test_a_token_signed_with_another_key_is_refused(client, asha, google):
    refused(finish(client, google, begin(client), key=signing_key("an-unknown-key")), 400)


def test_a_state_that_does_not_match_is_refused(client, asha, google):
    params = begin(client)
    refused(finish(client, google, params, state="forged-state"), 400)
    assert AuditEvent.objects.get(action="login_failed").changes["reason"] == "state"


def test_a_callback_without_a_start_is_refused(client, asha, google):
    params = begin(Client())
    refused(finish(client, google, params), 400)  # this browser never started: no state in its session


def test_a_callback_cannot_be_used_twice(client, asha, google):
    params = begin(client)
    assert finish(client, google, params).status_code == 302
    client.post("/accounts/logout/")
    refused(finish(client, google, params), 400)


def test_a_person_who_cancels_at_google_just_sees_a_page(client, asha, google):
    begin(client)
    response = client.get("/accounts/google/callback/", {"error": "access_denied", "state": "x"})
    assert response.status_code == 400 and "cancelled" in response.content.decode() and "_auth_user_id" not in client.session
    assert not AuditEvent.objects.filter(action="login_failed").exists()


def test_google_refusing_the_code_is_a_plain_failure(client, asha, google):
    params = begin(client)
    google.next_token = None
    response = client.get("/accounts/google/callback/", {"code": "bad", "state": params["state"]})
    assert response.status_code == 400 and "_auth_user_id" not in client.session


def test_the_callback_is_limited_per_address(client, asha, google, limits, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    limits(google_ip={"limit": 3, "seconds": 900})
    codes = [client.get("/accounts/google/callback/", {"code": "x", "state": "y"}).status_code for _ in range(5)]
    assert codes == [400, 400, 400, 429, 429]
    assert security_lines(caplog).count("FCB-SECURITY event=rate_limited kind=google ip=127.0.0.1") == 2
    assert all(SECURITY_LINE.match(line) for line in security_lines(caplog))


def test_the_password_still_works_after_google_refusals(client, asha, google):
    for _ in range(3):
        stranger = Client()
        finish(stranger, google, begin(stranger), email="stranger@du.ac.in")
    assert Client().post("/accounts/login/", {"username": asha.email, "password": PASSWORD}).status_code == 302


def test_nothing_secret_reaches_the_audit_log_or_the_security_log(client, asha, google, caplog):
    caplog.set_level(logging.DEBUG)
    finish(client, google, begin(client), email="stranger@du.ac.in")
    everything = " ".join(str(event.changes) + event.summary for event in AuditEvent.objects.all()) + " ".join(r.getMessage() for r in caplog.records)
    assert CLIENT_SECRET not in everything and "auth-code" not in everything and "ya29" not in everything and "eyJ" not in everything
