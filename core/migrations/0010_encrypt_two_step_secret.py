"""Stores the two-step secret encrypted (core/fields.py) and encrypts the secrets already in the table.

Forward: the column grows to hold the encrypted token, then every secret that is still plain text is replaced by its encrypted token. A value that already starts with
"enc1:" is left alone, so running it twice is safe and a wrong key can never turn a secret into an empty one. Backward: the tokens are decrypted again (needs the same
FIELD_ENCRYPTION_KEY) before the column shrinks. Nothing is deleted and nobody has to set two-step up again.
"""
from django.db import migrations

import core.fields
from core import crypto


def encrypt_existing(apps, schema_editor):
    User = apps.get_model("core", "User")
    connection = schema_editor.connection
    table = connection.ops.quote_name(User._meta.db_table)
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT id, two_step_secret FROM {table} WHERE two_step_secret <> '' AND two_step_secret NOT LIKE %s", [crypto.TEXT_PREFIX + "%"])  # nosec B608
        for pk, secret in cursor.fetchall():
            cursor.execute(f"UPDATE {table} SET two_step_secret = %s WHERE id = %s", [crypto.encrypt_text(secret), pk])  # nosec B608


def decrypt_existing(apps, schema_editor):
    User = apps.get_model("core", "User")
    connection = schema_editor.connection
    table = connection.ops.quote_name(User._meta.db_table)
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT id, two_step_secret FROM {table} WHERE two_step_secret LIKE %s", [crypto.TEXT_PREFIX + "%"])  # nosec B608
        for pk, token in cursor.fetchall():
            plain = crypto.decrypt_text(token)
            if not plain:
                raise RuntimeError("A two-step secret cannot be read. Set FIELD_ENCRYPTION_KEY to the key that encrypted it, then go back again.")
            cursor.execute(f"UPDATE {table} SET two_step_secret = %s WHERE id = %s", [plain, pk])  # nosec B608


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0009_retention_review_and_data_protection_officer"),
    ]

    operations = [
        migrations.AlterField(
            model_name="user",
            name="two_step_secret",
            field=core.fields.EncryptedCharField(
                blank=True, max_length=255, help_text="The authenticator secret, stored encrypted (core/fields.py). Reads back as plain text."),
        ),
        migrations.RunPython(encrypt_existing, decrypt_existing),
    ]
