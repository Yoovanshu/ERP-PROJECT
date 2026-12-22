"""A person's download of their own data (core/personal_data.py: export_person): it gathers what several modules hold, only theirs, in clear."""
import json

import pytest
from django.urls import reverse

from core import personal_data
from core.demo import PERSONAS
from core.models import AuditEvent, StoredFile
from core.tests.samples import picture, upload

STUDENT = "student@fcb.example"


def text_of(export):
    return json.dumps(export)


def test_the_export_of_a_demo_student_gathers_their_data_from_several_modules(demo_people):
    export = personal_data.export_person(demo_people[STUDENT])
    modules = export["modules"]
    assert {"core", "people", "profiles", "attendance", "assessments", "fees", "services", "grievance", "bookings", "electives", "academics"} <= set(modules)
    assert modules["people"]["people.Student"][0]["full_name"] == "Aarav Mehta"
    assert modules["people"]["people.Student"][0]["email"] == STUDENT
    assert len(modules["attendance"]["attendance.AttendanceRecord"]) > 20
    assert modules["assessments"]["assessments.Mark"] and modules["fees"]["fees.FeeRecord"] and modules["services"]["services.IssuedDocument"]
    assert modules["core"]["core.User"][0]["email"] == STUDENT


def test_the_export_holds_nobody_elses_data(demo_people):
    export = personal_data.export_person(demo_people[STUDENT])
    text = text_of(export)
    student = demo_people[STUDENT].student
    assert [row["id"] for row in export["modules"]["people"]["people.Student"]] == [str(student.pk)]
    for persona in PERSONAS:
        if persona["email"] != STUDENT:
            assert persona["email"] not in text, persona["email"]
            assert persona["name"] not in text, persona["name"]


def test_each_person_gets_only_their_own_rows(demo_people):
    first = personal_data.export_person(demo_people[STUDENT])["modules"]
    second = personal_data.export_person(demo_people["mcom@fcb.example"])["modules"]
    ids_first = {row["id"] for held in first.values() for rows in held.values() for row in rows}
    ids_second = {row["id"] for held in second.values() for rows in held.values() for row in rows}
    assert ids_first and ids_second and not ids_first & ids_second


def test_restricted_answers_are_in_clear_in_the_persons_own_download_and_the_ciphertext_is_not(demo_people):
    export = personal_data.export_person(demo_people[STUDENT])
    response = export["modules"]["profiles"]["profiles.FormResponse"][0]
    assert response["restricted_answers"] and "Category" in response["restricted_answers"]
    assert "restricted_blob" not in response
    assert "gAAAA" not in text_of(export)  # the start of every encrypted value
    assert "sensitive" in export["header"]["categories"]


def test_files_are_listed_by_name_kind_date_and_link_and_never_as_bytes(demo_people):
    export = personal_data.export_person(demo_people[STUDENT])
    documents = export["modules"]["services"]["services.IssuedDocument"]
    entry = next(row["file"] for row in documents if row["file"])
    assert set(entry) == {"name", "kind", "date", "download"}
    assert entry["download"].startswith("/files/") and entry["kind"] == "application/pdf"
    photo = export["modules"]["profiles"]["profiles.FormResponse"][0]["data"]["photo"]
    assert photo["download"].startswith("/files/") and photo["kind"].startswith("image/")
    assert "%PDF" not in text_of(export)


def test_the_header_names_the_site_the_time_and_the_kinds_of_data_present_and_the_whole_export_is_json(demo_people):
    export = personal_data.export_person(demo_people[STUDENT])
    header = export["header"]
    assert header["site"].startswith("Faculty of Commerce and Business") and header["generated_at"]
    assert header["person"] == {"id": demo_people[STUDENT].pk}
    assert {"identity", "contact", "academic", "attendance", "financial", "sensitive", "grievance", "account"} <= set(header["categories"])
    assert header["categories"] == sorted(header["categories"]) and set(header["modules"]) == set(export["modules"])
    assert json.loads(json.dumps(export)) == export


def test_internal_notes_of_a_grievance_are_not_in_the_persons_download(demo_people):
    from modules.grievance.models import Grievance, GrievanceMessage

    grievance = Grievance.objects.filter(submitted_by=demo_people[STUDENT]).first()
    GrievanceMessage.objects.create(grievance=grievance, body="Internal: check the earlier case", internal=True)
    GrievanceMessage.objects.create(grievance=grievance, body="We have looked into this and replied.", internal=False)
    text = text_of(personal_data.export_person(demo_people[STUDENT]))
    assert "We have looked into this and replied." in text and "Internal: check the earlier case" not in text


def test_an_anonymous_grievance_belongs_to_nobody_so_it_is_in_nobodys_download(demo_people):
    from modules.grievance.models import Grievance

    anonymous = Grievance.objects.create(ticket_no="GR-ANON-1", access_code="abc123", is_anonymous=True, category="other",
                                         subject="A private worry", description="Words only the sender knows.")
    assert anonymous.submitted_by_id is None
    for user in demo_people.values():
        assert "A private worry" not in text_of(personal_data.export_person(user))


def test_a_person_with_no_records_gets_a_header_and_their_account_only(make_user):
    export = personal_data.export_person(make_user("empty@test.example", "faculty", first_name="Emi"))
    assert set(export["modules"]) <= {"core"} and export["header"]["categories"]
    assert export["modules"]["core"]["core.User"][0]["email"] == "empty@test.example"


def test_the_export_writes_one_audit_entry_naming_tables_and_never_values(demo_people):
    before = AuditEvent.objects.filter(action="export").count()
    personal_data.export_person(demo_people[STUDENT], by=demo_people[STUDENT])
    assert AuditEvent.objects.filter(action="export").count() == before + 1
    event = AuditEvent.objects.filter(action="export").latest("at")
    assert event.summary == f"Personal data downloaded for user #{demo_people[STUDENT].pk}" and event.actor == demo_people[STUDENT]
    saved = json.dumps(event.changes)
    assert "people.Student" in saved
    for value in ("Aarav", STUDENT, "DU2025MBABA119"):
        assert value not in saved + event.summary


def test_private_files_the_person_owns_open_for_them_through_the_link_in_their_download(demo_people, client):
    user = demo_people[STUDENT]
    stored = StoredFile.from_upload(upload("scan.png", picture()), owner=user)
    link = reverse("core:stored_file", args=[stored.pk])
    rows = personal_data.export_person(user)["modules"]["core"]["core.StoredFile"]
    entry = next(row["file"] for row in rows if row["id"] == str(stored.pk))
    assert entry["download"] == link and entry["name"] == stored.original_name
    assert "/media/" not in text_of(rows)  # a private file has no public address
    client.force_login(user)
    assert client.get(link).status_code == 200


@pytest.mark.parametrize("who", ["office@fcb.example", "dean@fcb.example", "admin@fcb.example"])
def test_the_export_is_the_persons_own_data_so_no_one_else_gets_it_by_opening_the_link(demo_people, client, who):
    stored = StoredFile.from_upload(upload("private.png", picture()), owner=demo_people[STUDENT])
    client.force_login(demo_people[who])
    assert client.get(reverse("core:stored_file", args=[stored.pk])).status_code == 403


def test_no_credential_is_ever_in_a_download_the_two_step_secret_the_password_hash_and_the_codes(demo_people):
    from core import recovery_codes

    user = demo_people[STUDENT]
    secret = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
    user.two_step_secret, user.two_step_enabled = secret, True
    user.save(update_fields=["two_step_secret", "two_step_enabled"])
    recovery_codes.make_codes(user)
    assert user.password and user.has_usable_password()
    export = personal_data.export_person(user)
    text = text_of(export)
    assert secret not in text and user.password not in text and "pbkdf2_sha256" not in text
    keys = {key for held in export["modules"].values() for rows in held.values() for row in rows for key in row}
    assert not keys & {"password", "two_step_secret", "code_hash", "access_code"}
    assert "core.RecoveryCode" not in export["modules"]["core"]
    assert export["modules"]["core"]["core.User"][0]["email"] == STUDENT  # the rest of the account is still the person's to see


def test_every_declared_column_that_holds_a_credential_is_kept_out_of_the_download():
    """A new declaration of a password, secret, token or code column must be added to `SECRET_COLUMNS`, or this fails."""
    import re

    from core.personal_engine import SECRET_COLUMNS

    looks_secret = re.compile(r"password|secret|token|code_hash|access_code|otp", re.I)
    missing = [f"{item.model}.{name}" for _, item in personal_data.declarations() for name in item.fields
               if looks_secret.search(name) and f"{item.model}.{name}" not in SECRET_COLUMNS]
    assert not missing, "These columns look like credentials but would be put in a person's download: " + ", ".join(missing)
