"""What the generic export of a person's data (core/personal_engine.py) cannot do for Profiles.

The generic export lists each declared column. For profile answers that is not enough: the restricted answers are encrypted and must be
shown in clear (they are the person's own data), the old and new value of a restricted correction are encrypted too, and an answer to a
file, photo or signature question is the id of a private upload, which the person should see as a file entry (name, kind, date, link).
"""
from django.core.exceptions import ValidationError

from core import personal_files
from core.models import StoredFile

from .models import FieldChangeRequest, FormField, FormResponse

FILE_TYPES = ("file", "photo", "signature")


def _labels(schema_id):
    """{question key: label} for a form version, so the answers read as words."""
    return dict(FormField.objects.filter(section__schema_id=schema_id).values_list("key", "label"))


def _file_keys(schema_id):
    return set(FormField.objects.filter(section__schema_id=schema_id, field_type__in=FILE_TYPES).values_list("key", flat=True))


def _as_file_entries(answers, keys):
    """The answers of a form with each file, photo or signature answer shown as a file entry instead of an upload id."""
    shown = dict(answers or {})
    for key in keys & set(shown):
        try:
            stored = StoredFile.objects.filter(pk=shown[key]).first() if shown[key] else None
        except (ValueError, ValidationError):  # an answer that is not an upload id
            stored = None
        shown[key] = personal_files.file_entry(stored) if stored else None
    return shown


def enrich(held):
    """Change the generic export in place: restricted answers in clear and labelled, file answers as file entries. Returns it."""
    for row in held.get("profiles.FormResponse", []):
        response = FormResponse.objects.select_related("schema").get(pk=row["id"])
        if "data" in row:
            row["data"] = _as_file_entries(row["data"], _file_keys(response.schema_id))
        if "restricted_blob" in row:
            del row["restricted_blob"]  # the encrypted text is of no use to the person
            labels = _labels(response.schema_id)
            row["restricted_answers"] = {labels.get(key, key): value for key, value in response.restricted_data.items()}
    for row in held.get("profiles.FieldChangeRequest", []):
        change = FieldChangeRequest.objects.get(pk=row["id"])
        row["old_value"], row["new_value"] = change.values()  # plain for an ordinary question, decrypted for a restricted one
    return held
