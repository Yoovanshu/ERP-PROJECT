"""Anonymising a person (core/personal_data.py: anonymise_person): personal fields replaced, every row and all history kept, the account off,
one audit entry without the old values, only for the data protection officer, never for their own account or the last super admin."""
import json
from pathlib import Path

import pytest
from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from core import events, personal_data
from core.models import AuditEvent, Notification, Offboarding, StoredFile, User
from core.modules import registry
from core.personal_engine import SCRUBBED
from core.personal_files import sealed_root
from core.tests.samples import picture, upload

STUDENT, OTHER = "student@fcb.example", "mcom@fcb.example"
ORIGINALS = ["Aarav Mehta", STUDENT, "9505517861", "aarav.mehta61@example.com"]  # name, sign-in email, phone and personal email in the profile


def project_counts():
    return {model._meta.label: model._base_manager.count() for model in apps.get_models()
            if model._meta.app_label in {"core", "academics", "assessments", "attendance", "bookings", "electives", "fees", "grievance", "notices",
                                         "people", "phd", "placements", "profiles", "services", "spaces", "timetable"}}


def values_of(user, leave_out=()):
    """Everything declared about one person, as the export shows it, without writing an audit entry. `leave_out` names tables to skip."""
    held = {module.key: module.export_personal_data(user) for module in registry.in_dependency_order()}
    held = {key: {label: rows for label, rows in tables.items() if label not in leave_out} for key, tables in held.items()}
    return json.dumps(held, sort_keys=True)


@pytest.fixture
def student(demo_people):
    user = demo_people[STUDENT]
    user.phone = "9505517861"
    user.save(update_fields=["phone"])
    return user


def anonymise(user, officer, reason="A request from the person"):
    return personal_data.anonymise_person(user, reason, officer)


def test_it_replaces_the_names_emails_phones_and_restricted_answers_of_that_person(student, officer):
    profile = student.student.form_responses.get()
    assert profile.restricted_data and profile.data["personal_email"] == "aarav.mehta61@example.com"
    summary = anonymise(student, officer)
    assert {"core.User", "people.Student", "profiles.FormResponse", "core.Notification", "core.StoredFile"} <= set(summary)
    student.refresh_from_db()
    row = student.student
    row.refresh_from_db()
    assert student.email.endswith("@anonymised.invalid") and student.first_name == "Former user" and student.last_name == "" and student.phone == ""
    assert row.full_name == "Former student" and row.email == "" and row.phone == "" and row.date_of_birth is None and row.gender == ""
    profile.refresh_from_db()
    assert profile.data == {} and profile.restricted_blob == "" and profile.restricted_data == {}
    assert row.du_enrolment_no == "DU2025MBABA119"  # the university's own record number is kept (and flagged for the lawyer)


def test_no_trace_of_the_name_email_or_phone_is_left_except_where_the_register_says_it_stays(student, officer):
    from django.db import models

    anonymise(student, officer)
    stays = {"core.AuditEvent.summary", "services.IssuedDocument.snapshot", "core.Notification.body", "core.Notification.title"}
    found = {}
    for model in apps.get_models():
        if model._meta.app_label not in {"core", "people", "profiles", "fees", "attendance", "assessments", "grievance", "services", "bookings",
                                         "notices", "electives", "academics", "phd", "timetable", "spaces"}:
            continue
        for field in model._meta.concrete_fields:
            if not isinstance(field, (models.CharField, models.TextField, models.JSONField)) or f"{model._meta.label}.{field.name}" in stays:
                continue
            texts = [json.dumps(value) if isinstance(field, models.JSONField) else str(value) for value in model._base_manager.values_list(field.name, flat=True)]
            found[f"{model._meta.label}.{field.name}"] = [needle for needle in ORIGINALS if any(needle in text for text in texts)]
    assert {key: value for key, value in found.items() if value} == {}
    mine = Notification.objects.filter(user=student)
    assert not [n for n in mine if any(needle in n.title + n.body for needle in ORIGINALS)]


def test_it_keeps_every_row_and_deletes_nothing(student, officer):
    before = project_counts()
    anonymise(student, officer)
    after = project_counts()
    assert all(after[label] >= count for label, count in before.items()), {k: (before[k], after[k]) for k in before if after[k] < before[k]}
    grew = {label for label in before if after[label] > before[label]}
    assert grew <= {"core.Offboarding", "core.Notification", "core.AuditEvent"}  # switched off the usual way, the right people told of ended roles
    assert Offboarding.objects.filter(user=student, done_at__isnull=False).count() == 1


def test_other_people_are_left_exactly_as_they_were(student, officer, demo_people):
    others = [demo_people[email] for email in demo_people if email != STUDENT]
    skip = ("core.ApprovalAction",)  # a decision's comment on the student's own request is the student's data and is scrubbed with it
    before = {user.pk: values_of(user, skip) for user in others}
    anonymise(student, officer)
    assert {user.pk: values_of(user, skip) for user in others} == before
    other = User.objects.get(email=OTHER)
    assert other.is_active and other.student.full_name == "Sana Qureshi"
    from modules.profiles.models import FormResponse

    assert FormResponse.objects.exclude(student__user=student).exclude(restricted_blob="").exists()  # others keep their restricted answers


def test_it_is_safe_to_run_twice_and_the_second_run_changes_nothing(student, officer):
    first = anonymise(student, officer)
    assert first
    counts = lambda: {label: n for label, n in project_counts().items() if label != "core.AuditEvent"}  # noqa: E731  (each call writes its own entry)
    after_first = values_of(student), counts()
    assert anonymise(student, officer, "Again") == {}
    assert (values_of(student), counts()) == after_first
    assert AuditEvent.objects.filter(action="anonymise").count() == 2  # one entry for each call, the second saying nothing changed


def test_it_writes_one_audit_entry_that_names_the_fields_but_never_the_old_values(student, officer):
    last = AuditEvent.objects.latest("id").id
    anonymise(student, officer, "Request of the person, ticket 17")
    mine = AuditEvent.objects.filter(action="anonymise")
    assert mine.count() == 1
    event = mine.get()
    assert event.summary == f"Personal data anonymised for user #{student.pk}" and event.actor == officer
    assert event.object_type == "core.User" and event.object_id == str(student.pk)
    assert event.changes["tables"]["people.Student"] == ["date_of_birth", "email", "full_name", "gender", "phone", "photo"]
    assert "restricted_blob" in event.changes["tables"]["profiles.FormResponse"]
    assert event.changes["rows"]["people.Student"] == 1 and event.changes["reason"] == "Request of the person, ticket 17"
    assert event.changes["before"]["is_active"] is True and event.changes["after"]["is_active"] is False
    for entry in AuditEvent.objects.filter(id__gt=last):  # the switch-off writes its usual entries, and none holds what was removed
        written = entry.summary + json.dumps(entry.changes)
        assert not any(needle in written for needle in ORIGINALS), entry.summary


def test_it_switches_the_account_off_ends_the_roles_and_signs_the_person_out(student, officer):
    assert student.is_active and student.has_role("student")
    anonymise(student, officer)
    student = User.objects.get(pk=student.pk)
    assert student.is_active is False and not student.has_role("student") and not student.has_usable_password()
    assert student.session_version > 0 and student.two_step_enabled is False
    assert not student.recovery_codes.filter(retired_at__isnull=True).exclude(code_hash="").exists()


def test_an_account_that_is_already_off_stays_off_and_is_anonymised(student, officer):
    from core import lifecycle

    lifecycle.offboard(student, None, "Course completed")
    assert not User.objects.get(pk=student.pk).is_active
    summary = anonymise(student, officer)
    assert "people.Student" in summary
    assert Offboarding.objects.filter(user=student).count() == 1  # no second leaving was made
    reason = Offboarding.objects.get(user=student).reason
    assert reason.startswith(SCRUBBED) and "Course completed" not in reason


def test_files_are_sealed_not_deleted_and_nobody_can_open_them(student, officer, client, django_capture_on_commit_callbacks):
    stored = StoredFile.from_upload(upload("passport.png", picture()), owner=student)
    old_path = Path(stored.file.path)
    student.student.photo = stored
    student.student.save(update_fields=["photo"])
    link = reverse("core:stored_file", args=[stored.pk])
    client.force_login(student)
    assert old_path.exists() and client.get(link).status_code == 200  # the owner opens it before
    with django_capture_on_commit_callbacks(execute=True):
        anonymise(student, officer)
    stored.refresh_from_db()
    assert stored.is_sealed and stored.owner is None and stored.restricted is True and stored.original_name == "file.png"
    sealed = Path(stored.file.path)
    assert sealed.parent == sealed_root() and sealed.exists() and sealed.read_bytes() == picture()
    assert not old_path.exists()  # moved: the old copy is gone once the transaction has committed
    student.student.refresh_from_db()
    assert student.student.photo_id is None
    assert StoredFile.objects.filter(pk=stored.pk).exists()  # the row stays
    for who in (User.objects.get(pk=student.pk), User.objects.get(email="office@fcb.example"), User.objects.get(email="dean@fcb.example"),
                User.objects.get(email="admin@fcb.example"), officer):
        client.force_login(who)
        assert client.get(link).status_code in (302, 403), who.email  # 302: the anonymised account is off, so it is sent to sign in


def test_a_failure_in_any_module_changes_nothing_and_leaves_every_file_where_it_was(student, officer, monkeypatch, django_capture_on_commit_callbacks):
    from core.modules import registry

    stored = StoredFile.from_upload(upload("proof.png", picture()), owner=student)
    old_path = Path(stored.file.path)

    def broken(user, reason, by):
        raise RuntimeError("a module failed")

    monkeypatch.setattr(registry.get("services"), "anonymise_personal_data", broken)
    before, audit = values_of(student), AuditEvent.objects.filter(action="anonymise").count()
    with pytest.raises(RuntimeError), django_capture_on_commit_callbacks(execute=True):
        anonymise(student, officer)
    stored.refresh_from_db()
    assert not stored.is_sealed and stored.owner_id == student.pk and old_path.exists()  # still where the record expects it
    assert values_of(student) == before and AuditEvent.objects.filter(action="anonymise").count() == audit
    assert User.objects.get(pk=student.pk).is_active


def test_a_faculty_member_leaves_the_public_directory_and_the_photo_goes_to_the_sealed_folder(demo_people, officer, django_capture_on_commit_callbacks):
    teacher = demo_people["faculty@fcb.example"]
    person = teacher.faculty
    person.photo.save("meera.png", SimpleUploadedFile("meera.png", picture(), content_type="image/png"), save=True)
    old_path = Path(person.photo.path)
    person.is_public, person.is_dean = True, True
    person.save(update_fields=["is_public", "is_dean"])
    old_slug = person.slug
    with django_capture_on_commit_callbacks(execute=True):
        summary = anonymise(teacher, officer)
    person.refresh_from_db()
    assert summary["people.Faculty"] == 1
    assert person.full_name == "Former faculty member" and person.email == "" and person.bio == "" and person.publications == [] and person.areas == []
    assert person.slug.startswith("anonymised-") and person.slug != old_slug and person.is_public is False and person.is_dean is False
    assert not person.photo and not old_path.exists() and len(list(sealed_root().glob("*.png"))) >= 1
    assert Path(sealed_root()).exists()


def test_the_event_is_published_after_the_commit(student, officer, monkeypatch, django_capture_on_commit_callbacks):
    seen = []
    monkeypatch.setitem(events._handlers, "personal_data.anonymised", [lambda user_id: seen.append(user_id)])
    with django_capture_on_commit_callbacks(execute=True):
        anonymise(student, officer)
    assert seen == [student.pk]


# --- refusals ------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("who", ["office@fcb.example", "dean@fcb.example", "admin@fcb.example", "faculty@fcb.example", OTHER, "coordinator@fcb.example"])
def test_nobody_but_the_data_protection_officer_may_anonymise_a_person(student, demo_people, who):
    before = values_of(student)
    with pytest.raises(PermissionDenied, match="data protection officer"):
        anonymise(student, demo_people[who])
    with pytest.raises(PermissionDenied):
        anonymise(student, None)
    assert values_of(student) == before and User.objects.get(pk=student.pk).is_active
    assert not AuditEvent.objects.filter(action="anonymise").exists()


def test_the_officer_whose_role_has_ended_or_whose_account_is_off_may_not(student, officer):
    from core.services import end_role

    officer.is_active = False
    with pytest.raises(PermissionDenied):
        anonymise(student, officer)
    officer.is_active = True
    end_role(officer.role_assignments.get(role_id="data_protection_officer"))
    officer.clear_role_cache()
    with pytest.raises(PermissionDenied):
        anonymise(student, officer)
    assert User.objects.get(pk=student.pk).is_active


def test_the_officer_cannot_anonymise_their_own_account(demo_people, officer):
    before = values_of(officer)
    with pytest.raises(PermissionDenied, match="own account"):
        anonymise(officer, officer)
    assert values_of(officer) == before and User.objects.get(pk=officer.pk).is_active


def test_a_second_officer_may_anonymise_the_first(demo_people, officer, make_user):
    second = make_user("dpo2@test.example", "faculty", "data_protection_officer", first_name="Esha")
    anonymise(officer, second)
    assert personal_data.is_anonymised(User.objects.get(pk=officer.pk))


def test_the_last_active_super_admin_cannot_be_anonymised_but_one_of_two_can(demo_people, officer, make_user):
    admin = demo_people["admin@fcb.example"]
    before = values_of(admin)
    with pytest.raises(ValueError, match="last active super admin"):
        anonymise(admin, officer)
    assert values_of(admin) == before and User.objects.get(pk=admin.pk).is_active
    make_user("admin2@test.example", "super_admin", first_name="Ada")
    anonymise(admin, officer)
    assert not User.objects.get(pk=admin.pk).is_active


@pytest.mark.parametrize("reason", ["", "   ", None, "x" * 201])
def test_a_reason_is_needed_and_must_be_short(student, officer, reason):
    with pytest.raises(ValueError):
        anonymise(student, officer, reason)
    assert User.objects.get(pk=student.pk).is_active and not AuditEvent.objects.filter(action="anonymise").exists()


def test_an_anonymous_grievance_has_no_owner_so_anonymising_someone_leaves_it_alone(student, officer):
    from modules.grievance.models import Grievance

    anonymous = Grievance.objects.create(ticket_no="GR-ANON-2", access_code="zzz999", is_anonymous=True, category="other", subject="Keep me", description="Words")
    anonymise(student, officer)
    anonymous.refresh_from_db()
    assert anonymous.subject == "Keep me" and anonymous.access_code == "zzz999"


def test_a_conduct_grievance_keeps_its_text_but_loses_the_name_the_contact_and_the_tracking_code(student, officer):
    from modules.grievance.models import Grievance

    case = Grievance.objects.create(ticket_no="GR-C-1", access_code="abc123", submitted_by=student, name="Aarav Mehta", contact_email=STUDENT,
                                    category="conduct", subject="A conduct matter", description="What happened.")
    anonymise(student, officer)
    case.refresh_from_db()
    assert case.name == "Former user" and case.contact_email == "" and case.access_code == ""
    assert case.subject == "A conduct matter" and case.description == "What happened."


def test_a_sealing_warning_names_no_file_because_a_public_file_name_can_be_the_persons_name(tmp_path, caplog):
    import logging

    from core import personal_files

    stuck = tmp_path / "faculty" / "asha_rao.jpg"
    stuck.mkdir(parents=True)  # a folder where the file should be: removing it fails
    with caplog.at_level(logging.WARNING, logger="fcb.personal_data"):
        personal_files._remove_old_copy(stuck)
        personal_files._move_into_sealed(tmp_path / "faculty" / "asha_rao_missing.jpg", ".jpg")
    text = " ".join(record.getMessage() for record in caplog.records)
    assert "could not be removed" in text and "was not on disk" in text
    assert "asha" not in text.lower() and "rao" not in text.lower()
