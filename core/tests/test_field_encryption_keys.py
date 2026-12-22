"""The encryption key: production refuses an empty, invalid or SECRET_KEY-derived key, several keys can be listed so a key can be replaced,
`rotate_field_key` moves stored values to the current key, and a deploy check says so. Also the email backend refusal."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from django.conf import settings
from django.core import checks
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import override_settings

from core import crypto
from core.models import AuditEvent, User
from core.tests.helpers import FIELD_KEY, PRODUCTION_ENV

ROOT = Path(settings.BASE_DIR)
SECRET = "a-production-key-for-this-test-only-and-long-enough"
OLD_KEY = Fernet.generate_key().decode()
NEW_KEY = Fernet.generate_key().decode()


def start_production(**env):
    """Import the production settings in a new process with `env` added to a clean environment; returns (exit code, error text)."""
    keep = {key: value for key, value in os.environ.items() if key not in ("FIELD_ENCRYPTION_KEY", "FIELD_ENCRYPTION_KEYS_OLD", "EMAIL_BACKEND", "SECRET_KEY",
                                                                           "ALLOW_CONSOLE_EMAIL_IN_PRODUCTION", "DEMO_MODE", "DATABASE_URL", "POSTGRES_PASSWORD")}
    result = subprocess.run([sys.executable, "-c", "import config.settings.prod"], cwd=ROOT, capture_output=True, text=True, timeout=60,
                            env={**keep, "SECRET_KEY": SECRET, **PRODUCTION_ENV, **env})
    return result.returncode, result.stderr


# --- production settings ------------------------------------------------------------------------------------------

def test_production_starts_with_a_valid_separate_key():
    assert start_production() == (0, "")


@pytest.mark.parametrize("value", ["", "   "])
def test_production_refuses_an_empty_encryption_key(value):
    code, error = start_production(FIELD_ENCRYPTION_KEY=value)
    assert code != 0 and "FIELD_ENCRYPTION_KEY is empty" in error


def test_production_refuses_a_value_that_is_not_a_key():
    code, error = start_production(FIELD_ENCRYPTION_KEY="not-a-key")
    assert code != 0 and "not a valid encryption key" in error


def test_production_refuses_the_key_worked_out_from_secret_key():
    code, error = start_production(FIELD_ENCRYPTION_KEY=crypto.derived_field_key(SECRET))
    assert code != 0 and "worked out from SECRET_KEY" in error and crypto.derived_field_key(SECRET) not in error


def test_production_refuses_an_invalid_earlier_key_and_accepts_a_valid_one():
    code, error = start_production(FIELD_ENCRYPTION_KEYS_OLD="not-a-key")
    assert code != 0 and "FIELD_ENCRYPTION_KEYS_OLD holds a value that is not a valid" in error
    assert start_production(FIELD_ENCRYPTION_KEYS_OLD=f"{crypto.derived_field_key(SECRET)}, {OLD_KEY}") == (0, "")  # the derived key is fine as an EARLIER key


def test_the_one_time_script_prints_the_same_key_the_old_server_used():
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "lib" / "derived_field_key.py")], capture_output=True, text=True, timeout=60,
                            env={**os.environ, "SECRET_KEY": SECRET})
    assert result.returncode == 0 and result.stdout.strip() == crypto.derived_field_key(SECRET)
    assert SECRET not in result.stdout + result.stderr
    empty = subprocess.run([sys.executable, str(ROOT / "scripts" / "lib" / "derived_field_key.py")], capture_output=True, text=True, timeout=60,
                           env={key: value for key, value in os.environ.items() if key != "SECRET_KEY"})
    assert empty.returncode != 0 and empty.stdout == ""


def test_development_still_works_out_a_key_when_none_is_set():
    code = "from config.settings import dev; from core.crypto import derived_field_key; print(dev.FIELD_ENCRYPTION_KEY == derived_field_key(dev.SECRET_KEY), dev.FIELD_ENCRYPTION_KEYS_OLD)"
    clean = {key: value for key, value in os.environ.items() if key not in ("FIELD_ENCRYPTION_KEY", "FIELD_ENCRYPTION_KEYS_OLD", "SECRET_KEY")}
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60, env=clean)
    assert result.returncode == 0 and result.stdout.split(None, 1)[0] == "True" and result.stdout.strip().endswith("[]"), result.stderr


# --- several keys ---------------------------------------------------------------------------------------------------

def test_the_first_key_encrypts_and_any_listed_key_decrypts():
    with override_settings(FIELD_ENCRYPTION_KEY=OLD_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):
        old_json, old_text = crypto.encrypt_json({"a": 1}), crypto.encrypt_text("secret")
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[OLD_KEY]):
        assert crypto.decrypt_json(old_json) == {"a": 1} and crypto.decrypt_text(old_text) == "secret"
        fresh = crypto.encrypt_json({"a": 1})
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):
        assert crypto.decrypt_json(fresh) == {"a": 1}  # new data needs only the new key
        assert crypto.decrypt_json(old_json) == {}  # and the old key is really needed for the old data


# --- rotate_field_key ---------------------------------------------------------------------------------------------

def raw_secret(user):
    with connection.cursor() as cursor:
        cursor.execute("SELECT two_step_secret FROM core_user WHERE id = %s", [user.pk])
        return cursor.fetchone()[0]


@pytest.fixture
def old_world(make_user, structure, student):
    """A two-step secret and a restricted answer encrypted with OLD_KEY."""
    from modules.profiles.models import FormResponse, FormSchema

    with override_settings(FIELD_ENCRYPTION_KEY=OLD_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):
        staff = make_user("staff@test.example", "office_staff")
        staff.two_step_secret, staff.two_step_enabled = "JBSWY3DPEHPK3PXP", True
        staff.save()
        schema = FormSchema.objects.create(name="Form", lineage="form", status="published")
        response = FormResponse.objects.create(student=student, schema=schema)
        response.set_restricted({"category": "OBC"})
        response.save()
    return staff, response


def test_the_command_only_counts_until_it_is_told_to_apply(old_world):
    staff, response = old_world
    before = (raw_secret(staff), response.restricted_blob)
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[OLD_KEY]):
        from io import StringIO
        out = StringIO()
        call_command("rotate_field_key", stdout=out)
    assert "1 on an earlier key" in out.getvalue() and "Run again with --apply" in out.getvalue()
    assert (raw_secret(staff), type(response).objects.get(pk=response.pk).restricted_blob) == before


def test_apply_moves_everything_to_the_new_key_and_the_old_key_can_then_be_dropped(old_world):
    staff, response = old_world
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[OLD_KEY]):
        call_command("rotate_field_key", "--apply")
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):
        assert User.objects.get(pk=staff.pk).two_step_secret == "JBSWY3DPEHPK3PXP"
        assert type(response).objects.get(pk=response.pk).restricted_data == {"category": "OBC"}
        call_command("rotate_field_key")  # nothing is left on an earlier key
    event = AuditEvent.objects.filter(summary__startswith="Encryption key rotated").get()
    assert "OBC" not in str(event.changes) and "JBSWY" not in str(event.changes) and event.changes["after"]["re_encrypted"] == 2


def test_apply_twice_does_nothing_the_second_time(old_world):
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[OLD_KEY]):
        call_command("rotate_field_key", "--apply")
        call_command("rotate_field_key", "--apply")
    assert AuditEvent.objects.filter(summary__startswith="Encryption key rotated").count() == 1


def test_a_value_no_key_opens_is_left_untouched_and_the_command_stops_with_an_error(old_world):
    staff, response = old_world
    before = (raw_secret(staff), response.restricted_blob)
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_OLD=[]):  # the old key was forgotten
        with pytest.raises(CommandError, match="Do NOT remove any earlier key"):
            call_command("rotate_field_key", "--apply")
    assert (raw_secret(staff), type(response).objects.get(pk=response.pk).restricted_blob) == before


# --- deploy checks ----------------------------------------------------------------------------------------------------

def run_deploy_checks():
    return [message for message in checks.run_checks(include_deployment_checks=True) if message.id in ("fcb.W004", "fcb.W005")]


def test_the_deploy_check_warns_when_the_key_is_worked_out_from_secret_key():
    with override_settings(DEBUG=False, SECRET_KEY=SECRET, FIELD_ENCRYPTION_KEY=crypto.derived_field_key(SECRET)):
        found = [m for m in run_deploy_checks() if m.id == "fcb.W004"]
    assert len(found) == 1 and crypto.derived_field_key(SECRET) not in found[0].msg + found[0].hint


def test_the_deploy_check_warns_about_a_key_that_is_not_valid_and_is_quiet_for_a_good_one():
    with override_settings(DEBUG=False, FIELD_ENCRYPTION_KEY="nope"):
        assert [m.id for m in run_deploy_checks() if m.id == "fcb.W004"] == ["fcb.W004"]
    with override_settings(DEBUG=False, SECRET_KEY=SECRET, FIELD_ENCRYPTION_KEY=FIELD_KEY):
        assert [m for m in run_deploy_checks() if m.id == "fcb.W004"] == []
    with override_settings(DEBUG=True, FIELD_ENCRYPTION_KEY=crypto.derived_field_key(SECRET), SECRET_KEY=SECRET):
        assert [m for m in run_deploy_checks() if m.id == "fcb.W004"] == []  # development is allowed the worked-out key


# --- email backends ---------------------------------------------------------------------------------------

PRINTING = ["django.core.mail.backends.console.EmailBackend", "django.core.mail.backends.locmem.EmailBackend", "django.core.mail.backends.filebased.EmailBackend"]


@pytest.mark.parametrize("backend", PRINTING)
def test_production_refuses_a_backend_that_only_prints_or_stores_email(backend):
    code, error = start_production(EMAIL_BACKEND=backend)
    assert code != 0 and "ALLOW_CONSOLE_EMAIL_IN_PRODUCTION" in error


def test_production_starts_with_a_printing_backend_only_when_a_test_stack_says_so_on_purpose():
    assert start_production(EMAIL_BACKEND=PRINTING[0], ALLOW_CONSOLE_EMAIL_IN_PRODUCTION="true") == (0, "")
    assert start_production(EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend") == (0, "")


def test_an_empty_email_backend_in_the_environment_means_the_default_and_is_refused_in_production():
    code, error = start_production(EMAIL_BACKEND="")
    assert code != 0 and "ALLOW_CONSOLE_EMAIL_IN_PRODUCTION" in error


def test_the_deploy_check_warns_while_a_printing_backend_is_in_use_on_a_site_that_is_not_in_debug_mode():
    for backend in PRINTING:
        with override_settings(DEBUG=False, EMAIL_BACKEND=backend):
            assert [m.id for m in run_deploy_checks() if m.id == "fcb.W005"] == ["fcb.W005"]
    with override_settings(DEBUG=False, EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend"):
        assert [m for m in run_deploy_checks() if m.id == "fcb.W005"] == []
    with override_settings(DEBUG=True, EMAIL_BACKEND=PRINTING[0]):
        assert [m for m in run_deploy_checks() if m.id == "fcb.W005"] == []


def test_the_load_test_stack_says_on_purpose_that_it_may_print_email():
    text = (ROOT / "scripts" / "load" / "compose.load.yaml").read_text(encoding="utf-8")
    assert 'ALLOW_CONSOLE_EMAIL_IN_PRODUCTION: "true"' in text
