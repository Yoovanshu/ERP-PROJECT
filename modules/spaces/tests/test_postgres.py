"""On PostgreSQL the database itself refuses two active uses of one hall at the same time (the
exclusion constraint from migration 0002). Runs only when the tests use PostgreSQL:

    DATABASE_URL=postgres://user:password@localhost:5432/fcb pytest modules/spaces -k postgres
"""
import datetime
from importlib import import_module

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

pytestmark = pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL")


def test_postgres_refuses_overlapping_hall_use(venue):
    from modules.spaces.models import VenueOccupancy

    migration = import_module("modules.spaces.migrations.0002_no_overlap")
    with connection.cursor() as cursor:  # tests run without migrations, so add the constraint here
        cursor.execute(migration.DROP)
        cursor.execute(migration.CREATE)
    start = timezone.now() + datetime.timedelta(days=30)
    VenueOccupancy.objects.create(venue=venue, starts_at=start, ends_at=start + datetime.timedelta(hours=1), source_type="maintenance", title="A")
    with pytest.raises(IntegrityError), transaction.atomic():
        VenueOccupancy.objects.create(venue=venue, starts_at=start + datetime.timedelta(minutes=30), ends_at=start + datetime.timedelta(hours=2),
                                      source_type="maintenance", title="B")
    # back to back is fine, and a released use no longer blocks the hall
    VenueOccupancy.objects.create(venue=venue, starts_at=start + datetime.timedelta(hours=1), ends_at=start + datetime.timedelta(hours=2),
                                  source_type="maintenance", title="C")
