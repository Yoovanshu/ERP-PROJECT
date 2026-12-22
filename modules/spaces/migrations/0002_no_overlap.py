"""Database-level guarantee that a hall is never double booked (PostgreSQL only).

Refuses any two held or confirmed occupancy rows for the same hall whose time
ranges overlap. SQLite (used for quick local try-outs) skips this; the service
layer still checks, so behaviour is the same apart from this last safety net.
"""
from django.db import migrations

CREATE = """
CREATE EXTENSION IF NOT EXISTS btree_gist;
ALTER TABLE spaces_venueoccupancy ADD CONSTRAINT spaces_no_overlap
EXCLUDE USING gist (venue_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&)
WHERE (status IN ('held', 'confirmed'));
"""
DROP = "ALTER TABLE spaces_venueoccupancy DROP CONSTRAINT IF EXISTS spaces_no_overlap;"


def forwards(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(CREATE)


def backwards(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(DROP)


class Migration(migrations.Migration):
    dependencies = [("spaces", "0001_initial")]
    operations = [migrations.RunPython(forwards, backwards)]
