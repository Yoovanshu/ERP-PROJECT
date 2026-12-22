"""Encrypt restricted data (category, disability, Aadhaar, bank) and short secrets (the two-step secret) before they reach the database.

Keys: settings.FIELD_ENCRYPTION_KEY encrypts. settings.FIELD_ENCRYPTION_KEYS_OLD (a list, empty by default) holds earlier keys that may still
open what they encrypted, so a key can be replaced without losing anything.
Nothing here ever writes a key, a token or a decrypted value into a log line.
"""
import base64
import hashlib
import json
import logging

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings

logger = logging.getLogger("fcb.crypto")


class UnreadableData(RuntimeError):
    """Stored encrypted data that none of the configured keys can open (the key was changed or lost, or the text is damaged).

    Raised instead of returning an empty answer wherever an empty answer could be written back and overwrite the real, still recoverable, value."""


def derived_field_key(secret_key):
    """The key that development and the tests use when FIELD_ENCRYPTION_KEY is empty: worked out from SECRET_KEY. Production refuses it
    (config/settings/prod.py), because changing SECRET_KEY would then make every restricted answer unreadable."""
    return base64.urlsafe_b64encode(hashlib.sha256(secret_key.encode()).digest()).decode()


def key_list():
    """The configured keys, the one that encrypts first."""
    old = list(getattr(settings, "FIELD_ENCRYPTION_KEYS_OLD", None) or [])
    return [settings.FIELD_ENCRYPTION_KEY, *old]


def _fernet():
    return MultiFernet([Fernet(key.encode()) for key in key_list()])


def encrypt_json(data):
    if not data:
        return ""
    return _fernet().encrypt(json.dumps(data).encode()).decode()


def decrypt_json(token, strict=False):
    """The data in a token made by encrypt_json. An empty token is an empty answer ({}).

    A token that no configured key can open is logged (never its content) and reads as {}; with `strict=True` it raises UnreadableData instead.
    Use strict wherever the result may be changed and saved again: an empty answer written back would destroy the real one."""
    if not token:
        return {}
    try:
        return json.loads(_fernet().decrypt(token.encode()).decode())
    except (InvalidToken, ValueError):
        logger.error("Encrypted answers could not be read with the configured FIELD_ENCRYPTION_KEY and FIELD_ENCRYPTION_KEYS_OLD")
        if strict:
            raise UnreadableData(
                "Stored answers cannot be opened with the configured encryption keys. Nothing was changed. Put the key that encrypted them "
                "back (FIELD_ENCRYPTION_KEY, or FIELD_ENCRYPTION_KEYS_OLD for an earlier one) and try again."
            ) from None
        return {}


def key_state(token):
    """Which key opens a token: "empty" (nothing stored), "current" (the first key), "old" (an earlier key from FIELD_ENCRYPTION_KEYS_OLD) or
    "unreadable" (none of them). `rotate_field_key` uses it to count what still depends on an old key."""
    if not token:
        return "empty"
    try:
        Fernet(settings.FIELD_ENCRYPTION_KEY.encode()).decrypt(token.encode())
        return "current"
    except (InvalidToken, ValueError):
        pass
    try:
        _fernet().decrypt(token.encode())
        return "old"
    except (InvalidToken, ValueError):
        return "unreadable"


def rotate(token):
    """The same data, encrypted with the first key (MultiFernet.rotate). Raises UnreadableData when no key opens it. Never logs the token."""
    try:
        return _fernet().rotate(token.encode()).decode()
    except (InvalidToken, ValueError):
        raise UnreadableData("Stored text cannot be opened with the configured encryption keys.") from None


# --- short secrets stored in an ordinary text column (core/fields.py: EncryptedCharField) ---------------------------------------------------------

TEXT_PREFIX = "enc1:"  # marks an encrypted value; a value without it is read as it is (a column written before encryption was added)


def encrypt_text(text):
    """The text as an encrypted token starting with "enc1:" (empty text stays empty). Fernet adds a random part, so the same text gives a different token each time."""
    if not text:
        return ""
    return TEXT_PREFIX + _fernet().encrypt(str(text).encode()).decode()


def decrypt_text(stored):
    """The plain text for a stored value. Empty stays empty; a value without the prefix is returned as it is; a token that the current keys cannot open
    (the key was changed or lost) reads as empty and is logged, so a wrong key can never leak or invent a secret."""
    if not stored:
        return ""
    if not str(stored).startswith(TEXT_PREFIX):
        return stored
    try:
        return _fernet().decrypt(str(stored)[len(TEXT_PREFIX):].encode()).decode()
    except (InvalidToken, ValueError):
        logger.error("An encrypted value could not be read with the configured FIELD_ENCRYPTION_KEY and FIELD_ENCRYPTION_KEYS_OLD")
        return ""


def text_key_state(stored):
    """key_state for a value in a text column: "plain" for a value that was never encrypted (no "enc1:" prefix), otherwise as key_state."""
    if stored and not str(stored).startswith(TEXT_PREFIX):
        return "plain"
    return key_state(str(stored)[len(TEXT_PREFIX):] if stored else "")


def rotate_text(stored):
    """A text-column value (with its "enc1:" prefix) encrypted with the first key."""
    return TEXT_PREFIX + rotate(str(stored)[len(TEXT_PREFIX):])
