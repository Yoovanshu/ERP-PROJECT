"""Django settings for the COPY of the site that scripts/dev/browser_check.py starts. Used by nothing else.

It is the ordinary development settings with a few changes, all pointing at the throwaway folder named by FCB_BROWSER_CHECK_DIR:
the database is the copy made there, uploads and backups go there, the cache is a folder (so the server and the `manage.py` commands the
check runs, which are separate processes, see the same sign-in locks, as Redis lets them in production), and email is written to files
instead of being sent. Everything else (demo mode, two-step for staff, the background worker, the Google settings, the address of the site)
comes from the environment variables the check sets when it starts the server.
"""
import os
from pathlib import Path

from config.settings.dev import *  # noqa: F401,F403
from config.settings.dev import DATABASES

WORK = Path(os.environ["FCB_BROWSER_CHECK_DIR"])

DATABASES["default"]["NAME"] = str(WORK / "db.sqlite3")
DATABASES["default"]["OPTIONS"] = {"timeout": 30}  # the server, the check and the commands all open the same SQLite file
MEDIA_ROOT = WORK / "media"
PRIVATE_MEDIA_ROOT = WORK / "private_media"
BACKUP_DIR = WORK / "backups"
CACHES = {"default": {"BACKEND": "django.core.cache.backends.filebased.FileBasedCache", "LOCATION": str(WORK / "cache"), "TIMEOUT": 300}}
EMAIL_BACKEND = "django.core.mail.backends.filebased.EmailBackend"
EMAIL_FILE_PATH = str(WORK / "sent-mail")
