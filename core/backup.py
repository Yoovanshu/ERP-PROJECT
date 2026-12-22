"""Backups of everything that must be kept: the database, the uploads and (in standalone mode) the two secret keys.

`make_archive()` writes one zip file. It uses SQLite's own backup feature, so the copy is consistent even while the site is running
(copying db.sqlite3 by hand while people are using it is not safe). Nothing is ever deleted or overwritten: every backup is a new file.
Used by `python manage.py backup`, by `prepare_site` (a copy before a database update) and by the Windows app's "Back up now".

A server using PostgreSQL is backed up with `docker/backup.sh` instead; `make_archive` refuses there rather than make a copy that is missing the data.
"""
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.utils import timezone

KEY_FILES = ("secret_key.txt", "field_encryption_key.txt")  # standalone mode keeps these next to the data; a backup without them is useless

HOW_TO_RESTORE = """FCB-ERP backup

This zip holds the whole data of the site at the moment it was made:
  db.sqlite3        the database
  media/            public uploads (website images and documents)
  private_media/    private uploads (receipts, letters, certificates)
  secret_key.txt and field_encryption_key.txt   the two keys (without field_encryption_key.txt the encrypted profile answers cannot be read)

It contains personal data and the keys. Keep it somewhere safe and private.

To restore: stop the site, open its data folder, move the current files
out of the way (do not delete them), then copy the contents of this zip into the data folder and start the site again.
"""


class BackupNotPossible(Exception):
    """The database is not SQLite, so this function cannot copy it safely."""


def snapshot_database(target):
    """Write a consistent copy of the SQLite database to the file `target`. Returns the path."""
    if connection.vendor != "sqlite":
        raise BackupNotPossible("This backup works for SQLite only. A PostgreSQL server is backed up with docker/backup.sh.")
    connection.ensure_connection()
    target = Path(target)
    with closing(sqlite3.connect(str(target))) as destination:
        connection.connection.backup(destination)
    return target


def _add_folder(archive, folder, inside):
    folder = Path(folder)
    if not folder.is_dir():
        return
    for file in sorted(folder.rglob("*")):
        if file.is_file():
            archive.write(file, f"{inside}/{file.relative_to(folder).as_posix()}")


def make_archive(folder=None, label="backup"):
    """Make a new backup zip in `folder` (the BACKUP_DIR setting by default) and return its path.
    `label` goes into the file name, for example "before-update". Raises BackupNotPossible for a database other than SQLite."""
    folder = Path(folder or settings.BACKUP_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = timezone.localtime().strftime("%Y-%m-%d-%H%M%S")
    target = folder / f"fcb-erp-{label}-{stamp}.zip"
    number = 1
    while target.exists():  # two backups in the same second must not overwrite each other
        number += 1
        target = folder / f"fcb-erp-{label}-{stamp}-{number}.zip"
    with tempfile.TemporaryDirectory() as scratch:
        copy = snapshot_database(Path(scratch) / "db.sqlite3")
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(copy, "db.sqlite3")
            _add_folder(archive, settings.MEDIA_ROOT, "media")
            _add_folder(archive, settings.PRIVATE_MEDIA_ROOT, "private_media")
            data_dir = getattr(settings, "DATA_DIR", None)
            for name in KEY_FILES if data_dir else ():
                if (Path(data_dir) / name).is_file():
                    archive.write(Path(data_dir) / name, name)
            archive.writestr("README.txt", HOW_TO_RESTORE)
    return target


def latest_backup_age_hours(folder=None):
    """Hours since the newest backup zip in `folder`, or None when there is none."""
    folder = Path(folder or settings.BACKUP_DIR)
    zips = sorted(folder.glob("fcb-erp-*.zip"), key=lambda path: path.stat().st_mtime) if folder.is_dir() else []
    if not zips:
        return None
    return (timezone.now().timestamp() - zips[-1].stat().st_mtime) / 3600
