"""A text column that is stored encrypted (core/crypto.py) and read back as plain text.

    two_step_secret = EncryptedCharField(max_length=255, blank=True)

Python code sees the plain value, so `user.two_step_secret` and `pyotp.TOTP(user.two_step_secret)` work as before; the database column holds only the
encrypted token (it starts with "enc1:"), so a copy of the database, a backup or a SQL console never shows the secret. The key is FIELD_ENCRYPTION_KEY: lose it
and the values are unreadable (they read back as empty), in every backup too. An empty value is stored empty. Encrypted values cannot be searched or compared in
SQL, so never filter on this column except for the empty string.
"""
from django.db import models

from . import crypto


class EncryptedCharField(models.CharField):
    """A CharField whose database value is encrypted. `max_length` is the length of the ENCRYPTED text (about 145 characters for a 32 character secret)."""

    description = "Text stored encrypted with FIELD_ENCRYPTION_KEY"

    def from_db_value(self, value, expression, connection):
        return crypto.decrypt_text(value)

    def get_prep_value(self, value):
        return crypto.encrypt_text(super().get_prep_value(value))
