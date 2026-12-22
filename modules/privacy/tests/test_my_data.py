"""My data: what is held in plain words, the download (password again, three a day, audited), requests, the nominee, and the list of students under 18."""
import json

import pytest
from django.urls import reverse
from django.utils import timezone

from core import reauth
from core.models import AuditEvent
from modules.privacy import nominees, plan, rights, services
from modules.privacy.models import Nominee, RightsRequest

from .conftest import born, sign_in


def confirmed(client):
    """Mark the signed-in browser as having just typed the password again."""
    session = client.session
    session[reauth.SESSION_KEY] = int(timezone.now().timestamp())
    session.save()


def test_every_kind_of_signed_in_person_opens_my_data_and_a_visitor_is_sent_to_sign_in(client, world, notice):
    seen = 0
    for key, person in world.people.items():
        if person.user is None or key in ("website_editor", "ended_office_staff", "ended_dean"):  # no portal: they use the contact in the notice
            continue
        sign_in(client, person.user)
        page = client.get(reverse("privacy:my_data"))
        assert page.status_code == 200, key
        assert "Download my data" in page.content.decode() and "Who to ask about your data" in page.content.decode()
        seen += 1
    assert seen > 12
    for key in ("website_editor", "ended_office_staff"):
        sign_in(client, world.people[key].user)
        assert client.get(reverse("privacy:my_data")).status_code == 403, key
    sign_in(client, None)
    assert client.get(reverse("privacy:my_data"))["Location"].startswith("/accounts/login/")


def test_the_page_says_what_is_held_by_category_with_counts_and_only_about_the_person(client, student, faculty, notice):
    sign_in(client, student.user)
    page = client.get(reverse("privacy:my_data")).content.decode()
    assert "Who you are" in page and "Your account and sign-in" in page and "Reach the student about studies" in page and "Students" in page
    assert "Meera Test" not in page and faculty.user.email not in page  # another person's data is nowhere
    titles = [group["title"] for group in plan.held_by(student.user)]
    assert titles.index("Who you are") < titles.index("Your account and sign-in")


def test_the_contact_is_shown_or_the_promise_to_name_one(client, student, notice, settings):
    sign_in(client, student.user)
    assert "will name its data protection contact before launch" in client.get(reverse("privacy:my_data")).content.decode()
    settings.DATA_PROTECTION_CONTACT = "Data Protection Officer, dpo@commerce.example"
    assert "dpo@commerce.example" in client.get(reverse("privacy:my_data")).content.decode()


# --- the download --------------------------------------------------------------------------------------------------------------------

def test_the_download_asks_for_the_password_first(client, student, notice):
    sign_in(client, student.user)
    response = client.post(reverse("privacy:download"))
    assert response.status_code == 302 and response["Location"].startswith(reverse("core:reauth"))
    assert not AuditEvent.objects.filter(action="export").exists()


def test_the_download_is_a_json_file_of_their_own_data_and_is_audited(client, student, faculty, notice):
    sign_in(client, student.user)
    confirmed(client)
    response = client.post(reverse("privacy:download"))
    assert response.status_code == 200 and response["Content-Type"].startswith("application/json") and "attachment" in response["Content-Disposition"]
    assert "no-store" in response["Cache-Control"]
    data = json.loads(response.content)
    assert data["header"]["person"] == {"id": student.user.pk} and "people" in data["modules"]
    assert "Meera Test" not in response.content.decode()
    entry = AuditEvent.objects.filter(action="export").latest("id")
    assert entry.actor == student.user and "downloaded" in entry.summary and "Asha Rao" not in str(entry.changes)


def test_three_downloads_a_day_and_the_fourth_is_refused_with_a_message(client, student, notice):
    sign_in(client, student.user)
    confirmed(client)
    for _ in range(3):
        assert client.post(reverse("privacy:download")).status_code == 200
    refused = client.post(reverse("privacy:download"), follow=True)
    assert refused.redirect_chain and "3 times in the last 24 hours" in refused.content.decode()
    assert AuditEvent.objects.filter(action="export").count() == 3


def test_the_download_is_post_only(client, student, notice):
    sign_in(client, student.user)
    assert client.get(reverse("privacy:download")).status_code == 405


# --- requests ------------------------------------------------------------------------------------------------------------------------

def test_a_person_asks_for_a_correction_from_the_page_and_sees_its_status(client, student, officer, notice):
    sign_in(client, student.user)
    response = client.post(reverse("privacy:ask"), {"kind": "correction", "details": "My surname is spelt wrong"}, follow=True)
    row = RightsRequest.objects.get()
    assert row.user == student.user and row.status == "open" and row.ref_no in response.content.decode()
    page = client.get(reverse("privacy:my_data")).content.decode()
    assert row.ref_no in page and "Correct my data" in page and "Open" in page
    again = client.post(reverse("privacy:ask"), {"kind": "correction", "details": "More"}, follow=True)
    assert "already have an open request" in again.content.decode() and RightsRequest.objects.count() == 1
    assert client.post(reverse("privacy:ask"), {"kind": "access", "details": ""}).status_code == 302 and RightsRequest.objects.count() == 1  # not offered here


def test_erasure_needs_the_tick_and_the_password_again(client, student, notice):
    sign_in(client, student.user)
    url = reverse("privacy:ask")
    client.post(url, {"kind": "erasure", "details": "Erase me"})
    assert not RightsRequest.objects.exists()
    away = client.post(url, {"kind": "erasure", "details": "Erase me", "confirm": "on"})
    assert away["Location"].startswith(reverse("core:reauth")) and not RightsRequest.objects.exists()
    confirmed(client)
    client.post(url, {"kind": "erasure", "details": "Erase me", "confirm": "on"})
    assert RightsRequest.objects.get().kind == "erasure"


def test_a_person_can_only_see_and_send_their_own_requests(client, student, faculty, officer, notice):
    rights.open_request(faculty.user, "grievance", "Faculty secret words")
    sign_in(client, student.user)
    assert "Faculty secret words" not in client.get(reverse("privacy:my_data")).content.decode()
    assert list(rights.requests_of(student.user)) == []


# --- the nominee ---------------------------------------------------------------------------------------------------------------------

def test_one_nominee_is_current_and_the_history_is_kept(student, notice):
    first = nominees.name_nominee(student.user, "Sunil Rao", "sunil@example.org")
    second = nominees.name_nominee(student.user, "Priya Rao", "priya@example.org")
    first.refresh_from_db()
    assert nominees.current(student.user) == second and first.ended_at is not None and Nominee.objects.filter(user=student.user).count() == 2
    assert [n.pk for n in nominees.history(student.user)] == [second.pk, first.pk]
    nominees.remove_nominee(student.user)
    assert nominees.current(student.user) is None and Nominee.objects.count() == 2 and nominees.remove_nominee(student.user) is None


def test_the_nominee_must_be_somebody_else_with_a_real_address_and_a_repeat_is_refused(student, notice):
    with pytest.raises(services.PrivacyProblem, match="full name"):
        nominees.name_nominee(student.user, " ", "a@example.org")
    with pytest.raises(services.PrivacyProblem, match="email address"):
        nominees.name_nominee(student.user, "Sunil Rao", "not an address")
    with pytest.raises(services.PrivacyProblem, match="somebody else"):
        nominees.name_nominee(student.user, "Me Myself", student.user.email.upper())
    nominees.name_nominee(student.user, "Sunil Rao", "sunil@example.org")
    with pytest.raises(services.PrivacyProblem, match="already your nominee"):
        nominees.name_nominee(student.user, "Sunil Rao", "SUNIL@example.org")


def test_the_nominee_page_saves_changes_and_removes_and_the_audit_log_holds_no_name_or_address(client, student, notice):
    sign_in(client, student.user)
    client.post(reverse("privacy:nominee"), {"name": "Sunil Rao", "email": "sunil@example.org"})
    page = client.get(reverse("privacy:my_data")).content.decode()
    assert "Sunil Rao" in page and "Remove my nominee" in page
    client.post(reverse("privacy:nominee"), {"action": "remove"})
    assert nominees.current(student.user) is None
    assert not AuditEvent.objects.filter(summary__contains="Sunil").exists() and "sunil@example.org" not in str(list(AuditEvent.objects.values_list("changes", flat=True)))
    assert "Earlier nominees" in client.get(reverse("privacy:my_data")).content.decode()


# --- students under 18 and the office page ----------------------------------------------------------------------------------------------

def test_the_minor_chip_shows_on_the_office_page_only_for_a_student_under_18(client, student, office, notice):
    sign_in(client, office)
    url = reverse("people:student_detail", args=[student.pk])
    assert "Minor" not in client.get(url).content.decode()
    student.date_of_birth = born(16)
    student.save()
    page = client.get(url).content.decode()
    assert "Minor" in page and reverse("privacy:guardian", args=[student.pk]) in page
    student.date_of_birth = born(30)
    student.save()
    assert "Minor" not in client.get(url).content.decode()


def test_the_officer_sees_the_students_under_18_without_contact_details(client, student, officer, notice):
    student.date_of_birth = born(17)
    student.phone = "9812345678"
    student.save()
    sign_in(client, officer)
    page = client.get(reverse("privacy:minors")).content.decode()
    assert "Asha Rao" in page and "Minor" in page and "9812345678" not in page and student.user.email not in page
    assert "Students under 18" in client.get(reverse("privacy:queue")).content.decode()
    student.date_of_birth = born(30)
    student.save()
    assert "No student is under 18" in client.get(reverse("privacy:minors")).content.decode()


def test_the_minors_report_command_counts_and_lists_only_when_asked(student, office, notice):
    from io import StringIO

    from django.core.management import call_command

    out = StringIO()
    call_command("minors_report", stdout=out)
    assert "0 (0 with" in out.getvalue()
    student.date_of_birth = born(17)
    student.save()
    services.record_guardian_consent(student, ["email_copies"], "Sunil Rao", office)
    out = StringIO()
    call_command("minors_report", stdout=out)
    assert "1 (1 with" in out.getvalue() and "Asha Rao" not in out.getvalue()
    out = StringIO()
    call_command("minors_report", "--names", stdout=out)
    assert "Asha Rao" in out.getvalue() and "turns 18 on" in out.getvalue() and student.user.email not in out.getvalue()
