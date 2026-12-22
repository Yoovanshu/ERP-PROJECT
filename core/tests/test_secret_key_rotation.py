"""A planned SECRET_KEY change keeps old signatures valid through SECRET_KEY_FALLBACKS (incident response plan, section 6.5)."""
import os
import subprocess
import sys

import pytest
from django.conf import settings
from django.core import signing
from django.test import override_settings


def fallbacks_read_from(value):
    """What config.settings.base makes of SECRET_KEY_FALLBACKS=<value>, read in a fresh Python so the environment is the only input."""
    environment = {**os.environ, "SECRET_KEY_FALLBACKS": value}
    code = "from config.settings import base; print('|'.join(base.SECRET_KEY_FALLBACKS))"
    result = subprocess.run([sys.executable, "-c", code], cwd=settings.BASE_DIR, env=environment, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_the_fallback_keys_are_read_from_a_comma_list():
    assert fallbacks_read_from("old-key-one, old-key-two ,") == "old-key-one|old-key-two"


def test_no_fallback_keys_means_an_empty_list():
    assert fallbacks_read_from("") == ""


def test_a_value_signed_with_the_old_key_is_still_accepted_after_the_key_changes():
    with override_settings(SECRET_KEY="the-old-key-" + "a" * 40, SECRET_KEY_FALLBACKS=[]):
        token = signing.dumps({"welcome": 7}, salt="test.rotation")
    with override_settings(SECRET_KEY="the-new-key-" + "b" * 40, SECRET_KEY_FALLBACKS=["the-old-key-" + "a" * 40]):
        assert signing.loads(token, salt="test.rotation") == {"welcome": 7}


def test_without_the_fallback_the_old_signature_is_refused():
    with override_settings(SECRET_KEY="the-old-key-" + "a" * 40, SECRET_KEY_FALLBACKS=[]):
        token = signing.dumps({"welcome": 7}, salt="test.rotation")
    with override_settings(SECRET_KEY="the-new-key-" + "b" * 40, SECRET_KEY_FALLBACKS=[]):
        with pytest.raises(signing.BadSignature):
            signing.loads(token, salt="test.rotation")
