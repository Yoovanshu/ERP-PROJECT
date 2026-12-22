"""The privacy module's own personal data: declared, exported, anonymised with the evidence kept, and the officer's account held to two-step sign-in."""
import pytest
from django.urls import reverse

from core import personal_data
from core.models import User
from core.permissions import needs_two_step
from modules.privacy import nominees, rights, services
from modules.privacy.models import ConsentRecord, Nominee, RightsRequest

from .conftest import born, sign_in


def test_the_module_declares_everything_it_holds_and_nothing_is_left_undeclared():
    from core.modules import registry
    from core.tests.test_personal_data_registry import all_declarations, uncovered

    models = {item.model for item in registry.get("privacy").personal_data()}
    assert models == {"privacy.ConsentRecord", "privacy.RightsRequest", "privacy.Nominee"}
    left = uncovered(all_declarations(), {key: reason for key, (_, reason) in personal_data.exemptions().items()})
    assert not [line for line in left if line.startswith("privacy.")]


def test_the_download_includes_the_persons_consents_requests_and_nominee(student, notice):
    services.give_consent(student.user, "email_copies")
    rights.open_request(student.user, "correction", "Fix my name")
    nominees.name_nominee(student.user, "Sunil Rao", "sunil@example.org")
    held = personal_data.export_person(student.user, by=student.user)["modules"]["privacy"]
    assert held["privacy.ConsentRecord"][0]["purpose"] == "email_copies" and held["privacy.ConsentRecord"][0]["notice_version"] == "1.0"
    assert held["privacy.RightsRequest"][0]["details"] == "Fix my name" and held["privacy.Nominee"][0]["name"] == "Sunil Rao"


def test_anonymising_removes_the_words_and_names_and_keeps_the_evidence(student, office, officer, notice):
    student.date_of_birth = born(16)
    student.save()
    services.record_guardian_consent(student, ["email_copies"], "Sunil Rao", office)
    row = rights.open_request(student.user, "correction", "My phone is 9812345678")
    rights.decide(row, officer, "completed", "Corrected.")
    nominees.name_nominee(student.user, "Priya Rao", "priya@example.org")
    summary = personal_data.anonymise_person(student.user, "Rights request", officer)
    assert {"privacy.ConsentRecord", "privacy.RightsRequest", "privacy.Nominee"} <= set(summary)
    consent = ConsentRecord.objects.get(user=student.user, purpose="email_copies")
    assert consent.guardian_name == "" and consent.how == "guardian" and consent.notice_version == "1.0" and consent.given_at  # the evidence stays
    row.refresh_from_db()
    assert "9812345678" not in row.details and row.status == "completed" and row.decision_note == "Corrected." and row.due_on and row.ref_no
    nominee = Nominee.objects.get(user=student.user)
    assert nominee.name == "Former nominee" and nominee.email == "" and nominee.named_at
    assert RightsRequest.objects.count() == 1 and ConsentRecord.objects.filter(user=student.user).count() == 1  # nothing deleted
    assert personal_data.anonymise_person(User.objects.get(pk=student.user.pk), "Again", officer) == {}  # safe to run twice


def test_the_officer_needs_two_step_sign_in_like_office_staff(officer, student, faculty, office, dean, make_user):
    assert needs_two_step(officer) and needs_two_step(office) and needs_two_step(dean) and needs_two_step(make_user("a@test.example", "super_admin"))
    assert not needs_two_step(student.user) and not needs_two_step(faculty.user) and not needs_two_step(make_user("w@test.example", "website_editor"))


def test_an_officer_without_two_step_is_sent_to_set_it_up_when_the_site_requires_it(client, officer, student, notice, settings):
    settings.FCB = {**settings.FCB, "REQUIRE_TWO_STEP_FOR_STAFF": True}
    client.force_login(officer)
    response = client.get(reverse("privacy:queue"))
    assert response.status_code == 302 and response["Location"] == reverse("core:two_step_setup")
    client.force_login(student.user)
    assert client.get("/portal/my-data/").status_code in (200, 302) and client.get("/portal/my-data/").get("Location") != reverse("core:two_step_setup")


def test_an_officer_with_two_step_on_still_has_to_pass_it(client, officer, notice):
    officer.two_step_enabled = True
    officer.save()
    client.force_login(officer)
    assert client.get(reverse("privacy:queue"))["Location"].startswith(reverse("core:two_step_verify"))
    sign_in(client, officer)
    assert client.get(reverse("privacy:queue")).status_code == 200


def test_the_data_protection_contact_is_a_setting_with_an_empty_default():
    from django.conf import settings

    assert settings.DATA_PROTECTION_CONTACT == "" and settings.RIGHTS_REQUEST_DAYS == 30
