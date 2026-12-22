"""Sessions: sign out everywhere, idle and absolute time limits, the account page and the two commands."""
import time

import pytest
from django.contrib.auth.base_user import AbstractBaseUser
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client

from core import services
from core.models import AuditEvent, User
from core.tests.helpers import PASSWORD, sign_in

SAFARI = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
CHROME_ANDROID = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36"


def signed_in(email):
    client = Client()
    assert sign_in(client, email).status_code == 302
    return client


def age_session(client, quiet_minutes=0, signed_in_hours=0):
    """Make the session look as if the person was last seen so long ago, and signed in so long ago."""
    session = client.session
    now = int(time.time())
    session["last_seen"] = now - quiet_minutes * 60
    session["signed_in_at"] = now - int(signed_in_hours * 3600)
    session.save()


# --- sign out everywhere ----------------------------------------------------------------------------

def test_raising_the_session_version_signs_the_person_out_on_every_device(person):
    phone, laptop = signed_in(person.email), signed_in(person.email)
    assert phone.get("/portal/account/").status_code == 200
    services.end_all_sessions(person)
    assert phone.get("/portal/account/").status_code == 302
    assert laptop.get("/portal/account/").status_code == 302
    assert AuditEvent.objects.filter(action="sessions_ended").count() == 1


def test_the_button_signs_out_the_other_devices_and_keeps_this_one(person):
    phone, laptop = signed_in(person.email), signed_in(person.email)
    response = laptop.post("/accounts/sessions/end-others/")
    assert response.status_code == 302 and response.url == "/portal/account/"
    assert laptop.get("/portal/account/").status_code == 200
    assert phone.get("/portal/account/").status_code == 302
    event = AuditEvent.objects.get(action="sessions_ended")
    assert event.actor == person and event.summary == "Signed out everywhere: pat@test.example"


def test_the_button_works_only_for_the_person_who_is_signed_in(client, db):
    assert client.post("/accounts/sessions/end-others/").status_code == 302
    assert not AuditEvent.objects.filter(action="sessions_ended").exists()


def test_the_session_value_is_the_old_one_at_version_zero_and_changes_with_the_version(person, settings):
    settings.SECRET_KEY_FALLBACKS = ["an-older-secret-key"]
    assert person.get_session_auth_hash() == AbstractBaseUser._get_session_auth_hash(person)
    current, fallback = person.get_session_auth_hash(), next(person.get_session_auth_fallback_hash())
    person.session_version = 1
    assert person.get_session_auth_hash() != current
    assert next(person.get_session_auth_fallback_hash()) != fallback  # sessions kept alive by an older secret end too


def test_a_password_change_still_ends_the_other_sessions(person):
    phone, laptop = signed_in(person.email), signed_in(person.email)
    laptop.post("/accounts/password/", {"old_password": PASSWORD, "new_password1": "Zebra-Quartz-4471", "new_password2": "Zebra-Quartz-4471"})
    assert laptop.get("/portal/account/").status_code == 200
    assert phone.get("/portal/account/").status_code == 302


# --- idle and absolute limits ----------------------------------------------------------------------

def test_sign_in_starts_the_clock(person):
    client = signed_in(person.email)
    assert abs(client.session["signed_in_at"] - time.time()) < 5 and abs(client.session["last_seen"] - time.time()) < 5


def test_a_student_is_signed_out_after_two_hours_of_silence_but_not_before(person):
    client = signed_in(person.email)
    age_session(client, quiet_minutes=119)
    assert client.get("/portal/account/").status_code == 200
    age_session(client, quiet_minutes=121)
    response = client.get("/portal/account/")
    assert response.status_code == 302 and response.url == "/accounts/login/?next=/portal/account/"
    page = client.get(response.url)
    assert "You were signed out after 120 minutes without activity." in page.content.decode()


@pytest.mark.parametrize("role", ["office_staff", "dean", "super_admin", "website_editor"])
def test_staff_are_signed_out_after_half_an_hour_of_silence(make_user, role):
    user = make_user(f"{role}@test.example", role)
    client = signed_in(user.email)
    age_session(client, quiet_minutes=29)
    assert client.get("/portal/account/").status_code == 200
    age_session(client, quiet_minutes=31)
    response = client.get("/portal/account/")
    assert response.status_code == 302 and response.url.startswith("/accounts/login/")
    assert "after 30 minutes without activity" in client.get(response.url).content.decode()


def test_the_same_silence_signs_out_a_staff_member_but_not_a_student(office, person):
    staff, student = signed_in(office.email), signed_in(person.email)
    for client in (staff, student):
        age_session(client, quiet_minutes=45)
    assert staff.get("/portal/account/").status_code == 302
    assert student.get("/portal/account/").status_code == 200


def test_the_limits_come_from_settings(person, settings):
    settings.SESSION_IDLE_MINUTES = 10
    client = signed_in(person.email)
    age_session(client, quiet_minutes=11)
    assert client.get("/portal/account/").status_code == 302


def test_everyone_is_signed_out_twelve_hours_after_signing_in_even_when_active(person):
    client = signed_in(person.email)
    age_session(client, quiet_minutes=1, signed_in_hours=11.9)
    assert client.get("/portal/account/").status_code == 200
    age_session(client, quiet_minutes=1, signed_in_hours=12.1)
    response = client.get("/portal/account/")
    assert response.status_code == 302
    assert "You were signed out after 12 hours. Please sign in again." in client.get(response.url).content.decode()


def test_the_time_limit_is_in_the_audit_log(person):
    client = signed_in(person.email)
    age_session(client, quiet_minutes=121)
    client.get("/portal/account/")
    assert AuditEvent.objects.get(action="logout").summary == "Signed out after 120 minutes without activity"


def test_a_page_loaded_by_htmx_gets_a_redirect_header_not_a_whole_sign_in_page(person):
    client = signed_in(person.email)
    age_session(client, quiet_minutes=121)
    response = client.get("/portal/notifications/menu/", HTTP_HX_REQUEST="true", HTTP_HX_CURRENT_URL="http://testserver/portal/notifications/?show=unread")
    assert response.status_code == 204
    assert response["HX-Redirect"] == "/accounts/login/?next=/portal/notifications/%3Fshow%3Dunread"


def test_a_session_from_before_the_rule_starts_counting_at_its_next_request(person):
    client = Client()
    client.force_login(person)
    assert "signed_in_at" not in client.session
    assert client.get("/portal/account/").status_code == 200
    assert abs(client.session["signed_in_at"] - time.time()) < 5


def test_the_last_seen_time_is_written_at_most_once_a_minute(person):
    client = signed_in(person.email)
    session = client.session
    session["last_seen"] = recent = int(time.time()) - 30
    session.save()
    client.get("/portal/account/")
    assert client.session["last_seen"] == recent
    age_session(client, quiet_minutes=2)
    client.get("/portal/account/")
    assert abs(client.session["last_seen"] - time.time()) < 5


def test_static_files_and_the_icon_do_not_end_or_extend_a_session(person):
    client = signed_in(person.email)
    age_session(client, quiet_minutes=500)
    assert client.get("/favicon.ico").status_code != 302
    assert "_auth_user_id" in client.session


# --- the account page -----------------------------------------------------------------------------

def test_the_account_page_lists_recent_sign_ins_and_failed_attempts(person):
    sign_in(Client(), person.email, HTTP_USER_AGENT=CHROME_ANDROID, REMOTE_ADDR="198.51.100.7")  # the previous sign-in
    sign_in(Client(), person.email, "wrong-password-1")
    sign_in(Client(), person.email, "wrong-password-1")
    client = Client()
    sign_in(client, person.email, HTTP_USER_AGENT=SAFARI)
    page = client.get("/portal/account/").content.decode()
    assert "Recent sign-ins" in page and "Safari on Mac" in page and "Chrome on Android" in page and "198.51.100.7" in page
    assert "2 failed sign-in attempts" in page
    assert "Sign out on all other devices" in page


def test_the_account_page_says_when_there_were_no_failed_attempts(person):
    client = signed_in(person.email)
    assert "No failed attempts on your account since your previous sign-in." in client.get("/portal/account/").content.decode()


def test_only_the_last_ten_sign_ins_are_listed(person):
    for _ in range(12):
        signed_in(person.email)
    client = signed_in(person.email)
    assert client.get("/portal/account/").content.decode().count("Unknown browser") == 10


# --- the commands -----------------------------------------------------------------------------------

def test_the_command_signs_one_person_out_everywhere_and_leaves_others(person, make_user):
    other = make_user("lee@test.example", "student")
    mine, theirs = signed_in(person.email), signed_in(other.email)
    call_command("end_sessions", "--email", "PAT@test.example")
    assert mine.get("/portal/account/").status_code == 302
    assert theirs.get("/portal/account/").status_code == 200
    assert User.objects.get(pk=person.pk).session_version == 1 and User.objects.get(pk=other.pk).session_version == 0
    assert AuditEvent.objects.get(action="sessions_ended").actor is None


def test_the_command_can_sign_everyone_out_for_an_incident(person, office):
    mine, staff = signed_in(person.email), signed_in(office.email)
    call_command("end_sessions", "--all")
    assert mine.get("/portal/account/").status_code == 302 and staff.get("/portal/account/").status_code == 302
    assert AuditEvent.objects.get(action="sessions_ended").summary == "Signed out everywhere: all 2 accounts"
    assert sign_in(Client(), person.email).status_code == 302  # signing in again works


def test_the_command_needs_one_choice_and_a_real_account(person):
    with pytest.raises(CommandError):
        call_command("end_sessions")
    with pytest.raises(CommandError):
        call_command("end_sessions", "--email", "nobody@test.example")
    with pytest.raises(CommandError):
        call_command("end_sessions", "--all", "--email", person.email)
