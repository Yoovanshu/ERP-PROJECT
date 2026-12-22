"""The site's own database login may only read and add audit rows.

On PostgreSQL, when the limited login `fcb_app` exists, it loses the right to UPDATE, DELETE
and TRUNCATE the audit log. The database already refuses those with a trigger (core.0004); this takes the right away as well, so that a login which is not an owner
could not even try, and so that the protection does not rest on the trigger alone. A table made by `migrate` gets the site's default rights at once, which include
UPDATE and DELETE: this step is what removes them for the audit log on a new server. When the login does not exist (a laptop, SQLite, a server that has not
switched to the limited logins) it does nothing. Nothing is deleted and no row is touched. Reverse: nothing to undo (the rights are not given back).
"""
from django.db import migrations

STATEMENT = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fcb_app') THEN
        REVOKE UPDATE, DELETE, TRUNCATE ON core_auditevent FROM fcb_app;
    END IF;
END
$$;
"""


def restrict_the_audit_log_for_the_site_login(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(STATEMENT, params=None)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0013_outgoing_email_sensitive"),
    ]

    operations = [
        migrations.RunPython(restrict_the_audit_log_for_the_site_login, migrations.RunPython.noop),
    ]
