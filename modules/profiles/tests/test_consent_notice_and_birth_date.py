"""Profiles after the DPDP review: the consent text tells the truth and the consent records the notice version; the sensitive default questions are optional;
the date of birth has one source, the student record."""
import datetime
import importlib

import pytest
from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent
from modules.people.rules import is_under_18
from modules.privacy.models import PrivacyNotice
from modules.profiles import seed, selectors, services
from modules.profiles.models import FieldChangeRequest, FormField, FormResponse, FormSchema, FormSection

NOTICE = {"version": "1.0", "title": "Notice", "body": "x" * 80, "is_current": True}


def sign_in(client, user):
    from core.tests.matrix_world import sign_in as plain
    from modules.privacy import services as privacy

    privacy.acknowledge(user)
    plain(client, user)


@pytest.fixture
def form(structure, student):
    schema = FormSchema.objects.create(name="MBA profile", lineage="mba-profile", status="published", published_at=timezone.now(), consent_text=seed.CONSENT)
    schema.audience_types.add("MBA")
    section = FormSection.objects.create(schema=schema, title="About you", order=1)
    for n, (key, label, kind) in enumerate([("date_of_birth", "Date of birth", "date"), ("fathers_name", "Father's name", "text")], start=1):
        FormField.objects.create(section=section, key=key, label=label, field_type=kind, required=True, purpose="Certificates", order=n)
    return FormResponse.objects.create(student=student, schema=schema, status="draft")


# --- the consent text and the notice version -----------------------------------------------------------------------------------

def test_pressing_the_consent_button_records_the_notice_version(client, student, form):
    PrivacyNotice.objects.create(**NOTICE)
    sign_in(client, student.user)
    page = client.get(reverse("profiles:mine")).content.decode()
    assert "Privacy notice, version 1.0" in page and "delete" not in page.lower().split("how your data is used")[1][:2000]
    client.post(reverse("profiles:mine"), {"action": "consent"})
    form.refresh_from_db()
    assert form.consent_given_at is not None and form.consent_notice_version == "1.0"


def test_the_consent_is_recorded_with_no_version_when_no_notice_has_been_published(client, student, form):
    sign_in(client, student.user)
    client.post(reverse("profiles:mine"), {"action": "consent"})
    form.refresh_from_db()
    assert form.consent_given_at is not None and form.consent_notice_version == ""


def test_the_migration_marks_old_consents_corrects_only_the_exact_old_text_and_keeps_the_dates(structure, student):
    migration = importlib.import_module("modules.profiles.migrations.0004_consent_notice_version")
    old_schema = FormSchema.objects.create(name="Old", lineage="old", status="published", published_at=timezone.now(), consent_text=migration.OLD_TEXT)
    edited = FormSchema.objects.create(name="Edited", lineage="edited", status="published", published_at=timezone.now(), consent_text=migration.OLD_TEXT + " Our own line.")
    given = timezone.now() - datetime.timedelta(days=30)
    agreed = FormResponse.objects.create(student=student, schema=old_schema, consent_given_at=given)
    waiting = FormResponse.objects.create(student=student.__class__.objects.create(student_type_id="MBA", programme=student.programme, batch=student.batch, full_name="Other"), schema=old_schema)
    migration.apply(apps, None)
    for row in (old_schema, edited, agreed, waiting):
        row.refresh_from_db()
    assert old_schema.consent_text == migration.NEW_TEXT == seed.CONSENT and "delete" not in old_schema.consent_text.lower()
    assert edited.consent_text.endswith("Our own line.") and "deleted" in edited.consent_text
    assert agreed.consent_notice_version == "before-notice" and agreed.consent_given_at == given
    assert waiting.consent_notice_version == "" and waiting.consent_given_at is None


# --- the sensitive questions are optional ------------------------------------------------------------------------------------------

def test_the_default_forms_make_the_disability_blood_group_and_mothers_name_questions_optional_and_the_disability_one_restricted(structure):
    schemas = seed.build_schemas()
    assert len(schemas) == 3
    for schema in schemas.values():
        fields = {f.key: f for f in FormField.objects.filter(section__schema=schema)}
        assert not fields["pwbd"].required and fields["pwbd"].restricted
        assert not fields["blood_group"].required and not fields["blood_group"].restricted
        assert not fields["mothers_name"].required
        assert fields["disability_details"].restricted and not fields["disability_details"].required
        assert fields["full_name_records"].required and fields["fathers_name"].required  # the others are unchanged


def test_a_student_can_finish_the_form_without_the_sensitive_answers(structure, student):
    import random

    seed.build_schemas()
    response = services.response_for(student)
    answers = seed._answers(student, random.Random(1), complete=True)
    for key in ("pwbd", "blood_group", "mothers_name"):
        answers.pop(key, None)
    answers["photo"] = "a-file"
    student.date_of_birth = datetime.date(2001, 5, 14)  # the record holds it; the profile shows it
    student.save()
    answers.pop("date_of_birth", None)
    response.data = answers
    response.save()
    assert [f.key for f in services.missing_required(response)] == []


def test_existing_answers_are_untouched_by_the_seed_changes(structure, student):
    schemas = seed.build_schemas()
    kept = FormResponse.objects.create(student=student, schema=schemas["MBA"], data={"pwbd": "No", "blood_group": "B+", "mothers_name": "Sunita"})
    seed.build_schemas()  # the seed runs again: nothing is replaced
    kept.refresh_from_db()
    assert kept.data == {"pwbd": "No", "blood_group": "B+", "mothers_name": "Sunita"}


# --- one source for the date of birth -----------------------------------------------------------------------------------------------

def test_the_record_is_the_one_source_the_profile_answer_shows_it(form, student):
    form.data = {"date_of_birth": "1999-01-01"}  # an answer given before the record had a date
    form.save()
    assert services.answers_of(form)["date_of_birth"] == "1999-01-01"
    student.date_of_birth = datetime.date(2001, 5, 14)
    student.save()
    form.refresh_from_db()
    assert services.answers_of(form)["date_of_birth"] == "2001-05-14"
    assert selectors.profile_values(student)["date_of_birth"] == "2001-05-14"


def test_a_student_cannot_save_a_different_date_while_the_record_has_one(form, student):
    field = FormField.objects.get(section__schema=form.schema, key="date_of_birth")
    student.date_of_birth = datetime.date(2001, 5, 14)
    student.save()
    form.refresh_from_db()
    with pytest.raises(PermissionError, match="student record"):
        services.save_answer(form, field, "1990-01-01", student.user)
    services.save_answer(form, field, "2001-05-14", student.user)  # the same date is accepted and stores nothing
    form.refresh_from_db()
    assert "date_of_birth" not in form.data and form.student.date_of_birth == datetime.date(2001, 5, 14)


def test_a_date_that_cannot_be_a_birth_date_is_refused(form):
    field = FormField.objects.get(section__schema=form.schema, key="date_of_birth")
    today = timezone.localdate()
    for bad in (str(today + datetime.timedelta(days=1)), "1800-01-01", "not a date"):
        value, error = services.clean_value(field, {"value": bad})
        assert value is None and error, bad
    assert services.clean_value(field, {"value": "2001-05-14"}) == ("2001-05-14", None)


def test_verifying_a_profile_fills_an_empty_record_once_and_audits_without_the_date(form, student, office):
    field = FormField.objects.get(section__schema=form.schema, key="date_of_birth")
    services.save_answer(form, field, "2001-05-14", student.user)  # the record has none, so the answer is stored
    assert services.verify.__doc__ and form.data["date_of_birth"] == "2001-05-14"
    form.status = "submitted"
    form.save()
    services.verify(form, office)
    student.refresh_from_db()
    assert student.date_of_birth == datetime.date(2001, 5, 14)
    entry = AuditEvent.objects.filter(object_type="people.Student", action="update").latest("id")
    assert "2001" not in f"{entry.summary} {entry.changes}" and entry.actor == office


def test_verifying_never_overwrites_a_date_the_record_already_has_or_accepts_an_impossible_one(form, student, office):
    form.data = {"date_of_birth": "1990-01-01"}
    form.status = "submitted"
    form.save()
    student.date_of_birth = datetime.date(2001, 5, 14)
    student.save()
    services.verify(form, office)
    student.refresh_from_db()
    assert student.date_of_birth == datetime.date(2001, 5, 14)
    other = FormResponse.objects.create(student=student.__class__.objects.create(student_type_id="MBA", programme=student.programme, batch=student.batch, full_name="Other"),
                                        schema=form.schema, data={"date_of_birth": "2999-01-01"}, status="submitted")
    services.verify(other, office)
    other.student.refresh_from_db()
    assert other.student.date_of_birth is None


def test_an_approved_change_to_the_date_of_birth_writes_the_record_not_the_profile(form, student, office):
    field = FormField.objects.get(section__schema=form.schema, key="date_of_birth")
    student.date_of_birth = datetime.date(2001, 5, 14)
    student.save()
    form.status = "verified"
    form.save()
    with pytest.raises(ValueError):
        services.request_change(form, field, "not a date", "Typo", student.user)
    change = services.request_change(form, field, "2001-05-15", "The certificate says 15 May", student.user)
    services.decide_change(change, True, office)
    student.refresh_from_db()
    form.refresh_from_db()
    assert student.date_of_birth == datetime.date(2001, 5, 15) and "date_of_birth" not in form.data
    assert services.answers_of(form)["date_of_birth"] == "2001-05-15"


def test_the_audit_entry_of_a_date_of_birth_change_holds_neither_date(form, student, office):
    field = FormField.objects.get(section__schema=form.schema, key="date_of_birth")
    student.date_of_birth = datetime.date(2001, 5, 14)
    student.save()
    form.status = "verified"
    form.save()
    change = services.request_change(form, field, "2001-05-15", "The certificate says 15 May", student.user)
    services.decide_change(change, True, office)
    entry = AuditEvent.objects.filter(object_type="profiles.FieldChangeRequest", action="approve").latest("id")
    text = str(entry.changes) + entry.summary
    assert "2001" not in text and "[hidden]" in text and "date_of_birth" in text


def test_the_export_and_the_letters_use_the_record(form, student):
    student.date_of_birth = datetime.date(2001, 5, 14)
    student.save()
    form.data = {"date_of_birth": "1990-01-01"}
    form.save()
    header, rows = services.export_rows("mba-profile", ["date_of_birth"], [form])
    assert rows[0][-1] == "2001-05-14"


def test_the_demo_forms_put_the_date_on_the_record_and_the_disability_answer_in_the_encrypted_store(db, roles, settings):
    from io import StringIO

    from django.core.management import call_command

    from core.modules import registry

    settings.FCB = {**settings.FCB, "DEMO_MODE": True}
    call_command("seed_demo", "--only", *[m.key for m in registry.all() if m.key != "website"], stdout=StringIO())
    answered = list(FormResponse.objects.select_related("student"))
    assert answered
    assert all("date_of_birth" not in r.data and "pwbd" not in r.data for r in answered)
    assert all(r.student.date_of_birth is not None and not is_under_18(r.student.date_of_birth) for r in answered)
    assert any(r.restricted_data.get("pwbd") == "No" for r in answered)


def test_the_seeded_consent_text_makes_no_false_claim():
    text = seed.CONSENT
    assert "deleted" not in text.lower() and "delete" not in text.lower()
    assert "Your academic record is kept for good" in text and "1 year" in text and "My data" in text and "Only office staff can open them" in text
    for sentence in ("Each question tells you what it is used for.", "Questions marked optional can be left blank.", "Your academic record is kept for good."):
        assert sentence in text
