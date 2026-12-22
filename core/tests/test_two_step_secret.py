"""The two-step secret is stored encrypted (core/fields.py, core/crypto.py): the column never holds the plain secret, everything that reads it still works, a
wrong key reads as empty and is logged, and the migration encrypts the secrets already there."""
import importlib
import logging
from types import SimpleNamespace

import pyotp
from cryptography.fernet import Fernet
from django.apps import apps
from django.db import connection

from core import crypto, twostep
from core.models import User

MIGRATION = "core.migrations.0010_encrypt_two_step_secret"


def raw(user):
    """What the database column really holds for this account."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT two_step_secret FROM core_user WHERE id = %s", [user.pk])
        return cursor.fetchone()[0]


def set_raw(user, text):
    with connection.cursor() as cursor:
        cursor.execute("UPDATE core_user SET two_step_secret = %s WHERE id = %s", [text, user.pk])


def enrol(user, secret=None):
    user.two_step_secret, user.two_step_enabled = secret or pyotp.random_base32(), True
    user.save()
    return user.two_step_secret


def test_the_column_never_holds_the_plain_secret_and_python_still_reads_it_plain(make_user):
    user = make_user("staff@test.example", "office_staff")
    secret = enrol(user)
    stored = raw(user)
    assert stored.startswith("enc1:") and secret not in stored and len(stored) > 100
    assert User.objects.get(pk=user.pk).two_step_secret == secret
    assert list(User.objects.filter(pk=user.pk).values_list("two_step_secret", flat=True)) == [secret]


def test_a_sign_in_code_is_checked_against_the_decrypted_secret_and_works_once(make_user):
    user = make_user("staff@test.example", "office_staff")
    secret = enrol(user)
    fresh = User.objects.get(pk=user.pk)
    code = pyotp.TOTP(secret).now()
    assert twostep.verify_code(fresh, code) is True and twostep.verify_code(User.objects.get(pk=user.pk), code) is False
    assert twostep.match_code(User.objects.get(pk=user.pk).two_step_secret, pyotp.TOTP(secret).now()) is not None


def test_saving_other_fields_keeps_the_secret_and_a_secret_is_encrypted_afresh_each_time(make_user):
    user = make_user("staff@test.example", "office_staff")
    secret = enrol(user)
    first = raw(user)
    again = User.objects.get(pk=user.pk)
    again.first_name = "Renamed"
    again.save()
    assert User.objects.get(pk=user.pk).two_step_secret == secret and raw(user) != first  # a new random part, the same secret
    again.save(update_fields=["last_name"])  # not touching the column leaves it alone
    assert User.objects.get(pk=user.pk).two_step_secret == secret


def test_turning_it_off_empties_the_column_and_an_empty_secret_stays_empty(make_user):
    user = make_user("staff@test.example", "office_staff")
    assert raw(user) == ""
    enrol(user)
    user.two_step_secret, user.two_step_enabled = "", False
    user.save()
    assert raw(user) == "" and User.objects.get(pk=user.pk).two_step_secret == ""
    assert User.objects.filter(two_step_secret="").filter(pk=user.pk).exists()


def test_a_key_that_cannot_open_the_secret_reads_as_empty_and_is_logged_never_as_a_wrong_secret(make_user, settings, caplog):
    user = make_user("staff@test.example", "office_staff")
    enrol(user)
    settings.FIELD_ENCRYPTION_KEY = Fernet.generate_key().decode()
    with caplog.at_level(logging.ERROR, logger="fcb.crypto"):
        assert User.objects.get(pk=user.pk).two_step_secret == ""
    assert "could not be read" in caplog.text
    assert twostep.verify_code(User.objects.get(pk=user.pk), "123456") is False


def test_the_migration_encrypts_plain_secrets_and_is_safe_to_run_twice(make_user):
    migration = importlib.import_module(MIGRATION)
    user, other = make_user("a@test.example", "office_staff"), make_user("b@test.example", "student")
    secret = pyotp.random_base32()
    set_raw(user, secret)  # how the column looked before this change
    editor = SimpleNamespace(connection=connection)
    migration.encrypt_existing(apps, editor)
    first = raw(user)
    assert first.startswith("enc1:") and secret not in first and User.objects.get(pk=user.pk).two_step_secret == secret
    assert raw(other) == ""
    migration.encrypt_existing(apps, editor)
    assert raw(user) == first  # an encrypted value is left alone
    migration.decrypt_existing(apps, editor)  # and it can be undone
    assert raw(user) == secret


def test_the_text_helpers_leave_a_value_without_the_prefix_alone_and_never_raise_on_garbage():
    assert crypto.decrypt_text("") == "" and crypto.decrypt_text("PLAINSECRET") == "PLAINSECRET"
    assert crypto.decrypt_text("enc1:not-a-token") == "" and crypto.encrypt_text("") == ""
    assert crypto.decrypt_text(crypto.encrypt_text("JBSWY3DPEHPK3PXP")) == "JBSWY3DPEHPK3PXP"
