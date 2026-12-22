"""Standalone: the whole system on one computer, such as the Windows app. Not a data-centre server (that is `prod`).

What differs from `dev` and `prod`:
  - Plain HTTP on this computer's own address, so cookies are not marked "secure" and there is no redirect to HTTPS.
  - Everything that must be kept lives in ONE data folder (`FCB_DATA_DIR`): the database, uploads, the two secret keys and backups.
    The installed Windows app puts it in the signed-in person's own application-data folder, apart from the program, so an update or
    a reinstall never touches the data. Without `FCB_DATA_DIR` the project folder itself is the data folder (a copy run from source).
  - The two secret keys are made on the first start and kept in the data folder, so they are the same on every start and nobody
    has to set environment variables. Losing `field_encryption_key.txt` makes the encrypted profile answers unreadable: back it up with the data.
  - Static files are served straight from the apps (no `collectstatic` step) and uploads under /media/ are served by the site itself.

Switch it on with DJANGO_SETTINGS_MODULE=config.settings.standalone (the Windows launcher does). Every variable of `prod` that makes sense
here is still read from the environment (DATABASE_URL, ALLOWED_HOSTS, EMAIL_*, DEMO_MODE, REQUIRE_TWO_STEP_FOR_STAFF, SITE_URL).
"""
import base64
import hashlib
import os
import secrets
from pathlib import Path

from .base import *  # noqa: F401,F403
from .base import BASE_DIR, FCB, STORAGES, env, env_bool, env_list

DATA_DIR = BASE_DIR / env("FCB_DATA_DIR", "")  # an absolute value is used as it is; a relative one means "inside the project folder"
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _kept_secret(file_name, make, first_value=None):
    """A secret that is made once and kept in the data folder, so every later start reads the same one.
    `first_value` is used instead of a new random one when the file does not exist yet (to adopt an older key)."""
    path = DATA_DIR / file_name
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    value = first_value or make()
    path.write_text(value + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)  # only this person may read it (Windows keeps its own folder permissions and ignores most of this)
    except OSError:
        pass
    return value


DEBUG = env_bool("DEBUG", False)
SECRET_KEY = env("SECRET_KEY") or _kept_secret("secret_key.txt", lambda: secrets.token_urlsafe(50))

# A database made in development mode (which had no key file) was encrypted with a key worked out from the development secret.
# Keep using that one, or the encrypted answers in it could not be read. A new data folder gets a fresh random key.
_old_key = base64.urlsafe_b64encode(hashlib.sha256(b"dev-only-insecure-key-change-me-in-production").digest()).decode()
_existing_database = not env("DATABASE_URL") and (DATA_DIR / "db.sqlite3").exists()
FIELD_ENCRYPTION_KEY = env("FIELD_ENCRYPTION_KEY") or _kept_secret(
    "field_encryption_key.txt",
    lambda: base64.urlsafe_b64encode(os.urandom(32)).decode(),
    first_value=_old_key if _existing_database else None,
)

if not env("DATABASE_URL"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": DATA_DIR / "db.sqlite3",
            # Several requests at once are normal; wait for a write to finish instead of failing at once.
            "OPTIONS": {"timeout": 20, "transaction_mode": "IMMEDIATE"},
        }
    }

MEDIA_ROOT = DATA_DIR / "media"
PRIVATE_MEDIA_ROOT = DATA_DIR / "private_media"
BACKUP_DIR = DATA_DIR / "backups"
SERVE_MEDIA = True  # config/urls.py serves /media/ itself (there is no separate web server in front)

STORAGES["staticfiles"] = {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}
WHITENOISE_USE_FINDERS = True

# Several FCB-ERP sites on one computer (different ports) must not share sign-in cookies: browsers ignore the port number.
SESSION_COOKIE_NAME = "fcb_sessionid"
CSRF_COOKIE_NAME = "fcb_csrftoken"

# This computer only, unless the person chose to share the site on the network (FCB_HOST=0.0.0.0): then any name or address works.
if env("FCB_HOST", "127.0.0.1") not in ("127.0.0.1", "localhost", "::1"):
    ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "*")
else:
    ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]")

FCB["REQUIRE_TWO_STEP_FOR_STAFF"] = env_bool("REQUIRE_TWO_STEP_FOR_STAFF", False)
FCB["DEMO_MODE"] = env_bool("DEMO_MODE", False)
