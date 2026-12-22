"""Restricted answers that the configured keys cannot open (a lost or changed FIELD_ENCRYPTION_KEY) are never overwritten.

Before this fix an unreadable store read as {}: the next save wrote the student's one new answer over everything else, and approving a change request wrote
None. The real answers could no longer be recovered even after the right key came back."""
import logging

import pytest
from cryptography.fernet import Fernet
from django.test import override_settings
from django.utils import timezone

from core import crypto
from core.crypto import UnreadableData
from modules.profiles import restricted, services
from modules.profiles.models import FieldChangeRequest, FormField, FormResponse, FormSchema, FormSection

OLD_KEY = Fernet.generate_key().decode()
NEW_KEY = Fernet.generate_key().decode()


@pytest.fixture
def form(structure, student):
    schema = FormSchema.objects.create(name="MBA profile", lineage="mba-profile", status="published", published_at=timezone.now())
    schema.audience_types.add("MBA")
    section = FormSection.objects.create(schema=schema, title="About you", order=1)
    fields = {key: FormField.objects.create(section=section, key=key, label=label, purpose="Identity checks", restricted=True, order=n)
              for n, (key, label) in enumerate([("aadhaar", "Aadhaar number"), ("category", "Category")], start=1)}
    return {"schema": schema, "fields": fields}


@pytest.fixture
def sealed_response(form, student):
    """A response whose restricted answers were encrypted with OLD_KEY."""
    with override_settings(FIELD_ENCRYPTION_KEY=OLD_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):
        response = FormResponse.objects.create(student=student, schema=form["schema"], status="draft")
        response.set_restricted({"aadhaar": "1234 5678 9012", "category": "OBC"})
        response.save()
        change = services.request_change(response, form["fields"]["category"], "SC", "The certificate was issued late", student.user)
    return response.pk, change.pk


def stored_blob(pk):
    return FormResponse.objects.get(pk=pk).restricted_blob


def test_reading_answers_the_keys_cannot_open_raises_a_clear_error_instead_of_returning_nothing(sealed_response):
    pk, _ = sealed_response
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):
        with pytest.raises(UnreadableData, match="cannot be opened"):
            FormResponse.objects.get(pk=pk).restricted_data


def test_saving_an_answer_over_an_unreadable_store_is_refused_and_the_stored_answers_stay_exactly_as_they_were(sealed_response, form, office):
    pk, _ = sealed_response
    before = stored_blob(pk)
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):
        with pytest.raises(UnreadableData):
            services.save_answer(FormResponse.objects.get(pk=pk), form["fields"]["aadhaar"], "9999 8888 7777", office)
    assert stored_blob(pk) == before
    with override_settings(FIELD_ENCRYPTION_KEY=OLD_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):
        assert FormResponse.objects.get(pk=pk).restricted_data == {"aadhaar": "1234 5678 9012", "category": "OBC"}  # still recoverable


def test_approving_a_change_request_for_an_unreadable_store_is_refused_and_nothing_is_written(sealed_response, office):
    pk, change_pk = sealed_response
    before = stored_blob(pk)
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):
        with pytest.raises(UnreadableData):
            services.decide_change(FieldChangeRequest.objects.get(pk=change_pk), True, office)
    assert stored_blob(pk) == before
    assert FieldChangeRequest.objects.get(pk=change_pk).status == "pending"


def test_newly_restricting_a_question_does_not_touch_an_unreadable_store(sealed_response, form, office):
    pk, _ = sealed_response
    response = FormResponse.objects.get(pk=pk)
    response.data = {"aadhaar": "plain answer"}
    response.save()
    before = stored_blob(pk)
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):
        with pytest.raises(UnreadableData):
            restricted.protect_existing_answers(form["schema"], office)
        with pytest.raises(UnreadableData):
            restricted.field_has_answers(form["fields"]["aadhaar"])
    assert stored_blob(pk) == before


def test_answers_stay_readable_and_writable_when_the_old_key_is_listed(sealed_response, form, office):
    pk, _ = sealed_response
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[OLD_KEY]):
        response = FormResponse.objects.get(pk=pk)
        assert response.restricted_data["aadhaar"] == "1234 5678 9012"
        services.save_answer(response, form["fields"]["aadhaar"], "9999 8888 7777", office)
        assert FormResponse.objects.get(pk=pk).restricted_data == {"aadhaar": "9999 8888 7777", "category": "OBC"}
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):  # the write used the first key
        assert FormResponse.objects.get(pk=pk).restricted_data["aadhaar"] == "9999 8888 7777"


def test_a_student_with_no_restricted_answers_is_not_affected_by_a_changed_key(form, student):
    response = FormResponse.objects.create(student=student, schema=form["schema"], status="draft")
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):
        assert response.restricted_data == {}
        services.save_answer(response, form["fields"]["aadhaar"], "1111 2222 3333", student.user)
        assert FormResponse.objects.get(pk=response.pk).restricted_data == {"aadhaar": "1111 2222 3333"}


def test_an_unreadable_token_is_logged_without_any_value_and_reads_as_empty_unless_strict(caplog):
    with override_settings(FIELD_ENCRYPTION_KEY=OLD_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):
        token = crypto.encrypt_json({"aadhaar": "1234 5678 9012"})
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):
        with caplog.at_level(logging.ERROR, logger="fcb.crypto"):
            assert crypto.decrypt_json(token) == {}
            with pytest.raises(UnreadableData):
                crypto.decrypt_json(token, strict=True)
    logged = " ".join(record.getMessage() + str(record.exc_info) for record in caplog.records)
    assert len(caplog.records) == 2 and "could not be read" in logged
    assert token not in logged and "1234" not in logged and NEW_KEY not in logged and OLD_KEY not in logged
