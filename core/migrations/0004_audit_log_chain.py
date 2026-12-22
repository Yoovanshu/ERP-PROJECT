"""The audit log becomes append only and tamper-evident.

1. Two new columns, `prev_hash` and `hash`, a longer list of actions, and `actor` protected instead of set to null on user deletion
   (an UPDATE of an audit row is exactly what the log must never allow).
2. Fill the two columns for every event already in the log, in id order. This adds the chain to old rows; it changes nothing that
   was recorded. It runs BEFORE step 3, because step 3 forbids any UPDATE of the table.
3. On PostgreSQL only: a trigger that refuses UPDATE and DELETE of any row and TRUNCATE of the table, whoever sends it. SQLite (the
   laptop demo) has only the application's own guard in `AuditEvent`.

Reverse: the trigger and its function are dropped first, so the two columns can be removed again. Nothing else is touched.
"""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

# Kept as named constants so the PostgreSQL test can run the same statements (tests run without migrations).
FUNCTION = "core_auditevent_refuse_change"
CREATE_TRIGGERS = f"""
CREATE OR REPLACE FUNCTION {FUNCTION}() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'The audit log cannot be changed or deleted.';
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER core_auditevent_no_update_delete BEFORE UPDATE OR DELETE ON core_auditevent
    FOR EACH ROW EXECUTE FUNCTION {FUNCTION}();
CREATE TRIGGER core_auditevent_no_truncate BEFORE TRUNCATE ON core_auditevent
    FOR EACH STATEMENT EXECUTE FUNCTION {FUNCTION}();
"""
DROP_TRIGGERS = f"""
DROP TRIGGER IF EXISTS core_auditevent_no_update_delete ON core_auditevent;
DROP TRIGGER IF EXISTS core_auditevent_no_truncate ON core_auditevent;
DROP FUNCTION IF EXISTS {FUNCTION}();
"""
BATCH = 1000


def fill_hashes(apps, schema_editor):
    """Give every existing event its `prev_hash` and `hash`, walking in id order. Only the two new columns are written."""
    from core.audit_hash import event_hash, fields_of  # the same function the application uses to write and to check

    AuditEvent = apps.get_model("core", "AuditEvent")
    previous, last_id = "", 0
    while True:
        rows = list(AuditEvent.objects.filter(id__gt=last_id).order_by("id")[:BATCH])
        if not rows:
            break
        for event in rows:
            event.prev_hash = previous
            event.hash = event_hash(fields_of(event), previous)
            previous = event.hash
        AuditEvent.objects.bulk_update(rows, ["prev_hash", "hash"])
        last_id = rows[-1].id


def create_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(CREATE_TRIGGERS, params=None)


def drop_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(DROP_TRIGGERS, params=None)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0003_sign_in_protection"),
    ]

    operations = [
        migrations.AddField(
            model_name="auditevent",
            name="hash",
            field=models.CharField(
                blank=True,
                default="",
                help_text="SHA-256 over this event and prev_hash. See core/audit_hash.py.",
                max_length=64,
            ),
        ),
        migrations.AddField(
            model_name="auditevent",
            name="prev_hash",
            field=models.CharField(
                blank=True,
                default="",
                help_text="The hash of the event before this one (empty for the first).",
                max_length=64,
            ),
        ),
        migrations.AlterField(
            model_name="auditevent",
            name="action",
            field=models.CharField(
                choices=[
                    ("create", "Created"),
                    ("update", "Updated"),
                    ("delete", "Deleted"),
                    ("view_restricted", "Viewed restricted data"),
                    ("login", "Signed in"),
                    ("export", "Exported"),
                    ("approve", "Approved"),
                    ("reject", "Rejected"),
                    ("publish", "Published"),
                    ("issue", "Issued"),
                    ("login_failed", "Sign-in failed"),
                    ("logout", "Signed out"),
                    ("locked", "Locked after failed attempts"),
                    ("password_reset_requested", "Password reset requested"),
                    ("password_changed", "Password changed"),
                    ("sessions_ended", "Signed out everywhere"),
                    ("two_step_failed", "Two-step code failed"),
                    ("view_file", "Opened a private file"),
                    ("demo_login", "Demo sign-in"),
                    ("admin_change", "Changed in the maintainer admin"),
                    ("cms_change", "Changed in the website editor"),
                    ("role_granted", "Role given"),
                    ("role_ended", "Role ended"),
                    ("audit_check", "Audit log checked"),
                ],
                max_length=24,
            ),
        ),
        migrations.AlterField(
            model_name="auditevent",
            name="actor",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.RunPython(fill_hashes, migrations.RunPython.noop),
        migrations.RunPython(create_triggers, drop_triggers),
    ]
