"""Make a backup zip of the database, the uploads and (standalone mode) the secret keys.

    python manage.py backup                    into the backups folder
    python manage.py backup --to "D:\\Backups"   into another folder, for example a USB drive

Safe to run while the site is running. Every backup is a new file; nothing is overwritten or deleted. SQLite only: a PostgreSQL server is backed up
with docker/backup.sh. How to restore: the README.txt inside each zip.
"""
from django.core.management.base import BaseCommand, CommandError

from core.backup import BackupNotPossible, make_archive


class Command(BaseCommand):
    help = "Make a backup zip of all the data (database, uploads, keys). Safe while the site is running."

    def add_arguments(self, parser):
        parser.add_argument("--to", help="Folder to put the zip in (default: the backups folder).")
        parser.add_argument("--label", default="backup", help="A word for the file name, for example before-update.")

    def handle(self, *args, **options):
        try:
            path = make_archive(options.get("to"), options["label"])
        except BackupNotPossible as error:
            raise CommandError(str(error)) from error
        self.stdout.write(self.style.SUCCESS(f"Backup saved: {path}"))
