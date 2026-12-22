"""An ID card print file has no owner: nobody keeps the right to open it, or finds it in their own download, after their office role ends."""
import pytest
from django.urls import reverse

from core import personal_data, services as core_services
from core.models import RoleAssignment, StoredFile
from core.personal_files import is_sealed_name
from modules.services import background, services
from modules.services.models import CardSheet, ServiceType
from modules.services.seed import seed_reference

from .samples import PROFILE


@pytest.fixture
def desk(db, roles, structure, monkeypatch, settings):
    seed_reference()
    settings.FCB_ASYNC_TASKS = True
    monkeypatch.setattr(services, "profile_values", lambda student: dict(PROFILE))
    monkeypatch.setattr(services, "missing_for", lambda student, stype: [])
    monkeypatch.setattr(services, "pdf_bytes", lambda html: b"%PDF-1.4 test")
    return {t.key: t for t in ServiceType.objects.all()}


@pytest.fixture
def sheet(desk, student, make_user):
    clerk = make_user("clerk@test.example", "office_staff", "faculty")
    made = background.queue_card_sheet("print", clerk, student_ids=[student.pk])
    background.build_sheet(made)
    made.save()
    return made


def open_as(client, person, sheet):
    client.force_login(person)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    return client.get(reverse("core:stored_file", args=[sheet.file_id]))


def test_the_print_file_is_stored_with_no_owner(sheet):
    assert sheet.file_id and sheet.file.owner_id is None and sheet.file.restricted is False
    assert sheet.requested_by.email == "clerk@test.example"  # who asked is still recorded, for accountability


def test_someone_whose_office_role_ended_can_no_longer_open_the_sheet_or_find_it_in_their_download(sheet, make_user, client):
    clerk = sheet.requested_by
    admin = make_user("admin@test.example", "super_admin")
    assert open_as(client, clerk, sheet).status_code == 200  # still office staff
    core_services.end_role(RoleAssignment.objects.get(user=clerk, role_id="office_staff"), by=admin)
    clerk.clear_role_cache()
    assert not clerk.has_role("office_staff") and clerk.has_role("faculty")
    assert open_as(client, clerk, sheet).status_code == 403
    assert f"/files/{sheet.file_id}/" not in str(personal_data.export_person(clerk, by=clerk))


def test_current_office_staff_still_open_the_sheet_and_the_student_and_dean_do_not(sheet, office, student, make_user, client):
    assert open_as(client, office, sheet).status_code == 200
    assert open_as(client, sheet.requested_by, sheet).status_code == 200
    assert open_as(client, student.user, sheet).status_code == 403
    assert open_as(client, make_user("dean@test.example", "dean"), sheet).status_code == 403


def test_the_sheet_is_still_sealed_when_a_student_on_it_is_anonymised(sheet, student, make_user):
    officer = make_user("dpo@test.example", "faculty", "data_protection_officer")
    summary = personal_data.anonymise_person(student.user, "Rights request SR-9", officer)
    sheet.refresh_from_db()
    assert summary.get("services.CardSheet") == 1 and is_sealed_name(sheet.file.file.name)
    assert CardSheet.objects.count() == 1 and StoredFile.objects.filter(pk=sheet.file_id).exists()
