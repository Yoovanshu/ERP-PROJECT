"""Re-encrypt everything that is stored encrypted with the current FIELD_ENCRYPTION_KEY, so an earlier key can be retired.

    python manage.py rotate_field_key            count what depends on an earlier key (changes nothing)
    python manage.py rotate_field_key --apply    re-encrypt it with the current key

Before: take a backup (`manage.py backup`), put the NEW key in FIELD_ENCRYPTION_KEY and the OLD one in FIELD_ENCRYPTION_KEYS_OLD, restart.
After a clean `--apply` (no unreadable items) the old key can be removed from FIELD_ENCRYPTION_KEYS_OLD. Keep the old key, and a backup made with it, for as
long as the backups that need it exist. It covers the restricted answers of the Profile Builder (and the old and new value of a change request for one) and the
two-step secrets. Nothing is deleted; a value that no key opens is counted, left exactly as it is, and makes the command stop with an error at the end.
Safe to run twice. The audit entry holds counts only.
"""
from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from core import audit, crypto


def _tally():
    return {"current": 0, "old": 0, "unreadable": 0, "plain": 0}


def _model(app_label, name):
    try:
        return apps.get_model(app_label, name)
    except LookupError:  # the module is not installed
        return None


class Command(BaseCommand):
    help = "Count (or with --apply, re-encrypt) the stored values that an earlier encryption key still opens."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Re-encrypt with the current key. Without it nothing is changed.")

    def handle(self, *args, **options):
        apply = options["apply"]
        totals = {}
        with transaction.atomic():
            self._restricted_answers(apply, totals)
            self._change_requests(apply, totals)
            self._two_step_secrets(apply, totals)
            moved = sum(row["old"] for row in totals.values()) if apply else 0
            if moved:
                audit.log("update", summary=f"Encryption key rotated: {moved} stored values re-encrypted with the current key",
                          changes={"after": {"re_encrypted": moved, "by_kind": {name: row["old"] for name, row in totals.items()}}})
        for name, row in totals.items():
            self.stdout.write(f"{name}: {row['current']} on the current key, {row['old']} {'re-encrypted' if apply else 'on an earlier key'}, "
                              f"{row['unreadable']} unreadable" + (f", {row['plain']} not encrypted" if row["plain"] else ""))
        unreadable = sum(row["unreadable"] for row in totals.values())
        waiting = sum(row["old"] for row in totals.values())
        if unreadable:
            raise CommandError(f"{unreadable} stored values cannot be opened with any configured key. They were left exactly as they are. Do NOT remove any "
                               "earlier key: put the key that encrypted them in FIELD_ENCRYPTION_KEYS_OLD and run this again.")
        if apply:
            self.stdout.write(self.style.SUCCESS("Done. Nothing depends on an earlier key now: it can be removed from FIELD_ENCRYPTION_KEYS_OLD."))
        elif waiting:
            self.stdout.write(f"{waiting} stored values still use an earlier key. Run again with --apply to move them to the current key.")
        else:
            self.stdout.write(self.style.SUCCESS("Nothing uses an earlier key."))

    def _restricted_answers(self, apply, totals):
        model = _model("profiles", "FormResponse")
        row = totals.setdefault("restricted answers", _tally())
        if model is None:
            return
        for pk, blob in list(model.objects.exclude(restricted_blob="").values_list("pk", "restricted_blob")):
            state = crypto.key_state(blob)
            row[state] += 1
            if apply and state == "old":
                model.objects.filter(pk=pk).update(restricted_blob=crypto.rotate(blob))  # update(): only this column, not updated_at

    def _change_requests(self, apply, totals):
        model = _model("profiles", "FieldChangeRequest")
        row = totals.setdefault("change requests for restricted answers", _tally())
        if model is None:
            return
        for change in list(model.objects.filter(restricted=True).only("pk", "old_value", "new_value")):
            fresh = {}
            for column in ("old_value", "new_value"):
                token = getattr(change, column)
                state = crypto.key_state(token) if isinstance(token, str) else "empty"
                if state != "empty":
                    row[state] += 1
                if apply and state == "old":
                    fresh[column] = crypto.rotate(token)
            if fresh:
                model.objects.filter(pk=change.pk).update(**fresh)

    def _two_step_secrets(self, apply, totals):
        """The column is read raw: the field class would hand back the plain secret (or nothing for an unreadable one)."""
        table = apps.get_model("core", "User")._meta.db_table
        row = totals.setdefault("two-step secrets", _tally())
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT id, two_step_secret FROM {table} WHERE two_step_secret <> ''")  # nosec B608  the table name comes from the model
            stored = cursor.fetchall()
            for pk, value in stored:
                state = crypto.text_key_state(value)
                row[state] += 1
                if apply and state == "old":
                    cursor.execute(f"UPDATE {table} SET two_step_secret = %s WHERE id = %s", [crypto.rotate_text(value), pk])  # nosec B608
