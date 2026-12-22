"""Get the data ready to run the site: create or update the tables, load the department's reference data, and in demo mode the practice people.

    python manage.py prepare_site

Safe to run on every start (the Windows app does). In order:
  1. If the database already holds data and a database update is waiting, make a backup zip first (label "before-update"), so an update
     of the program can never cost data.
  2. Create or update the tables (migrate).
  3. Load the real department data (seed_reference; it only adds what is missing).
  4. Only when DEMO_MODE is on AND there are no accounts yet: load the practice people (seed_demo). Never into a database that has accounts.
"""
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.backup import BackupNotPossible, make_archive


def update_is_waiting():
    """True when the database already has tables and some migrations are not applied yet."""
    executor = MigrationExecutor(connection)
    already_used = "django_migrations" in connection.introspection.table_names()
    return already_used and bool(executor.migration_plan(executor.loader.graph.leaf_nodes()))


class Command(BaseCommand):
    help = "Create or update the tables, load the department data, and (demo mode, empty database only) the practice people."

    def handle(self, *args, **options):
        if update_is_waiting():
            try:
                path = make_archive(label="before-update")
                self.stdout.write(f"A copy of the data was saved first: {path}")
            except BackupNotPossible:
                self.stdout.write("The database is not SQLite, so no copy was made here: make sure your server backup is current.")
        call_command("migrate", interactive=False, verbosity=0)
        call_command("seed_reference", verbosity=0)
        from core.models import User

        if settings.FCB.get("DEMO_MODE") and not User.objects.exists():
            call_command("seed_demo")
        self.stdout.write(self.style.SUCCESS("The site is ready."))
