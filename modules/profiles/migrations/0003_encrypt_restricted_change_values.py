"""Encrypts the old and new values of change requests that were stored in clear for a restricted question.

Before this change, a change request for category, disability, Aadhaar or bank details kept the old answer (and the new one) as plain text,
and the office page printed it. This migration finds those rows, encrypts both values with the same key as the profile answers
(core.crypto), and marks the row `restricted`. After it, the values are shown only through the audited reveal step. Nothing is deleted;
running it twice changes nothing (a row already marked restricted is skipped).
"""
from django.db import migrations

from core.crypto import encrypt_json


def encrypt_values(apps, schema_editor):
    Change = apps.get_model("profiles", "FieldChangeRequest")
    Field = apps.get_model("profiles", "FormField")
    for change in Change.objects.filter(restricted=False).select_related("response"):
        is_restricted = Field.objects.filter(section__schema_id=change.response.schema_id, key=change.field_key, restricted=True).exists()
        if not is_restricted:
            continue
        change.old_value = encrypt_json({"value": change.old_value})
        change.new_value = encrypt_json({"value": change.new_value})
        change.restricted = True
        change.save(update_fields=["old_value", "new_value", "restricted"])


class Migration(migrations.Migration):
    dependencies = [("profiles", "0002_change_values_restricted")]
    operations = [migrations.RunPython(encrypt_values, migrations.RunPython.noop)]
