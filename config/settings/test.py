"""Settings used by the automated tests."""
import tempfile
from pathlib import Path

from .dev import *  # noqa: F401,F403

# Tests that save files (letters, receipts, photos) write into a throwaway folder in the system temp area, never into
# the project's own media and private_media folders, which hold real uploads.
_TEST_FILES = Path(tempfile.mkdtemp(prefix="fcb-test-files-"))
MEDIA_ROOT = _TEST_FILES / "media"
PRIVATE_MEDIA_ROOT = _TEST_FILES / "private_media"

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

# Rate limits and lockouts count in the cache. Tests always use the in-process cache, even if REDIS_URL is set in the environment.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
TRUSTED_PROXY_COUNT = 0
