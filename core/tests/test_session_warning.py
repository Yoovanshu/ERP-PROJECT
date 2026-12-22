"""The warning before a sign-out for silence (WCAG 2.2.1): the seconds the page is given, and the one endpoint behind "Stay signed in".

The server stays the only authority. These tests prove the endpoint restarts only the silence clock, never the fixed total time, never revives
an ended session, works only for a signed-in person with POST and the CSRF token, and is rate limited; and that the page carries the dialog
(with the server's numbers) for a signed-in person only.
"""
import re
import time
from pathlib import Path

import pytest
from django.test import Client

from core import session_clock
from core.tests.test_sessions import age_session, signed_in

URL = "/accounts/session/extend/"
JS = Path(__file__).resolve().parents[2] / "ui" / "static" / "ui" / "js" / "session-warning.js"


def post(client, **extra):
    return client.post(URL, **extra)


# --- the endpoint ---------------------------------------------------------------------------------

def test_stay_signed_in_restarts_the_silence_clock_and_says_how_long_is_left(person):
    client = signed_in(person.email)
    age_session(client, quiet_minutes=110)
    response = post(client)
    assert response.status_code == 200
    data = response.json()
    assert 119 * 60 <= data["idle_left"] <= 120 * 60 and data["ends_by"] == "idle" and data["left"] == data["idle_left"]
    assert abs(client.session["last_seen"] - time.time()) < 5


def test_the_staff_limit_applies_to_staff(office):
    client = signed_in(office.email)
    age_session(client, quiet_minutes=25)
    data = post(client).json()
    assert 29 * 60 <= data["left"] <= 30 * 60


def test_it_never_touches_the_time_since_sign_in(person):
    client = signed_in(person.email)
    age_session(client, quiet_minutes=1, signed_in_hours=3)
    before = client.session["signed_in_at"]
    post(client)
    assert client.session["signed_in_at"] == before


def test_it_cannot_run_past_the_fixed_total_time(person):
    client = signed_in(person.email)
    age_session(client, quiet_minutes=100, signed_in_hours=11.98)  # 72 seconds before the twelve hours are up
    data = post(client).json()
    assert data["ends_by"] == "absolute" and data["left"] <= 72 and data["absolute_left"] == data["left"]
    assert data["idle_left"] > data["left"]  # the silence clock was extended, and still the total time ends the session


def test_a_session_past_the_total_time_is_signed_out_and_not_revived(person):
    client = signed_in(person.email)
    age_session(client, quiet_minutes=1, signed_in_hours=12.1)
    response = post(client)
    assert response.status_code == 302 and response.url.startswith("/accounts/login/")
    assert client.get("/portal/account/").status_code == 302


def test_a_session_past_the_silence_limit_is_signed_out_and_not_revived(person):
    client = signed_in(person.email)
    age_session(client, quiet_minutes=125)
    response = post(client)
    assert response.status_code == 302 and response.url.startswith("/accounts/login/")
    assert client.get("/portal/account/").status_code == 302


def test_nobody_signed_in_gets_a_refusal_and_nothing_else(client, db):
    response = post(client)
    assert response.status_code == 401 and response.json() == {"error": "signed_out"}


def test_a_get_is_refused_and_does_not_restart_the_clock(person):
    client = signed_in(person.email)
    age_session(client, quiet_minutes=0)
    stale = int(time.time()) - 30  # younger than the minute the middleware waits before it rewrites last_seen
    session = client.session
    session["last_seen"] = stale
    session.save()
    response = client.get(URL)
    assert response.status_code == 405 and response["Allow"] == "POST"
    assert client.session["last_seen"] == stale


def test_the_csrf_token_is_required(person):
    client = Client(enforce_csrf_checks=True)
    from core.tests.helpers import PASSWORD

    page = client.get("/accounts/login/")
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()).group(1)
    assert client.post("/accounts/login/", {"username": person.email, "password": PASSWORD, "csrfmiddlewaretoken": token}).status_code == 302
    assert client.post(URL).status_code == 403


def test_pressing_it_over_and_over_is_rate_limited(person):
    client = signed_in(person.email)
    codes = [post(client).status_code for _ in range(22)]
    assert codes[:20] == [200] * 20 and codes[20:] == [429, 429]


def test_the_answer_is_never_cached(person):
    client = signed_in(person.email)
    assert "no-store" in post(client)["Cache-Control"]


# --- the numbers the page is given ---------------------------------------------------------------

def test_the_clock_reads_the_same_limits_as_the_middleware(person, office, rf):
    for user, limit in ((person, 120 * 60), (office, 30 * 60)):
        request = rf.get("/")
        request.user = user
        request.session = {"signed_in_at": 1000, "last_seen": 1000}
        clock = session_clock.remaining(request, now=1000 + 600)
        assert clock["idle_left"] == limit - 600 and clock["ends_by"] == "idle"
        assert session_clock.remaining(request, now=1000 + limit)["left"] == 0  # at the limit the middleware signs the person out too


def test_a_session_without_a_clock_has_no_numbers(person, rf):
    request = rf.get("/")
    request.user = person
    request.session = {}
    assert session_clock.remaining(request) is None


def test_the_warning_lead_time_is_a_setting_and_defaults_to_two_minutes(person, rf, settings):
    request = rf.get("/")
    request.user = person
    request.session = {"signed_in_at": 1, "last_seen": 1}
    assert session_clock.remaining(request, now=2)["warn_seconds"] == 120
    settings.SESSION_WARNING_SECONDS = 45
    assert session_clock.remaining(request, now=2)["warn_seconds"] == 45


# --- the page ------------------------------------------------------------------------------------

def test_a_signed_in_page_carries_the_dialog_with_the_servers_numbers(person):
    client = signed_in(person.email)
    html = client.get("/portal/account/").content.decode()
    assert 'id="session-warning"' in html and 'role="alertdialog"' in html
    assert 'aria-labelledby="session-warning-title"' in html and 'aria-describedby="session-warning-text"' in html
    assert "Stay signed in" in html and "Sign out now" in html and "You will be signed out soon" in html
    left = int(re.search(r'data-left="(\d+)"', html).group(1))
    assert 119 * 60 <= left <= 120 * 60
    assert 'data-warn="120"' in html and 'data-extend-url="/accounts/session/extend/"' in html
    assert "ui/js/session-warning.js" in html


def test_the_dialog_also_shows_on_a_public_page_for_a_signed_in_person(person):
    client = signed_in(person.email)
    assert 'id="session-warning"' in client.get("/security/").content.decode()


def test_a_visitor_gets_neither_the_dialog_nor_the_script(client, db):
    for path in ("/security/", "/accounts/login/"):
        html = client.get(path).content.decode()
        assert "session-warning" not in html


def test_the_script_uses_no_inline_code_and_no_eval():
    text = JS.read_text(encoding="utf-8")
    assert "eval(" not in text and "innerHTML" not in text and "new Function" not in text
    assert "/accounts/session/extend/" not in text  # the address comes from the page, not from the script
    assert "data-extend-url" in text
