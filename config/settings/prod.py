"""Production (college server or AWS). Everything sensitive comes from the environment."""
from cryptography.fernet import Fernet

from core.crypto import derived_field_key
from core.logging import production_logging

from .base import *  # noqa: F401,F403
from .base import EMAIL_BACKEND, FCB, LOGGING, STORAGES, env, env_bool, env_list

DEBUG = False
SECRET_KEY = env("SECRET_KEY")
# Refuse the shipped placeholders, so a copy of .env.example that was never filled in cannot become a live server.
if not SECRET_KEY or SECRET_KEY.startswith(("dev-only", "change-me")) or len(SECRET_KEY) < 32:
    raise RuntimeError("Set a real SECRET_KEY in the environment before running in production (at least 32 random characters; "
                       ".env.example shows how to make one).")

# The key that encrypts restricted answers and two-step secrets must be its own value. Left empty, development works one out from SECRET_KEY, and
# then changing SECRET_KEY (which a leak or a leaver makes necessary) would silently make every one of them unreadable; and anyone who ever sees
# SECRET_KEY would also be able to open them. So production refuses an empty key, one that is not a valid key, and the one worked out from SECRET_KEY.
FIELD_ENCRYPTION_KEY = (env("FIELD_ENCRYPTION_KEY") or "").strip()
FIELD_ENCRYPTION_KEYS_OLD = env_list("FIELD_ENCRYPTION_KEYS_OLD", "")
_KEY_HELP = ("Make a key with: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\" and keep a copy of it apart from the "
             "server. A server that already holds data must first move its current key into it with manage.py rotate_field_key.")
if not FIELD_ENCRYPTION_KEY:
    raise RuntimeError("FIELD_ENCRYPTION_KEY is empty. Production will not run with the key that is worked out from SECRET_KEY. " + _KEY_HELP)
for _name, _key in [("FIELD_ENCRYPTION_KEY", FIELD_ENCRYPTION_KEY), *[("FIELD_ENCRYPTION_KEYS_OLD", old) for old in FIELD_ENCRYPTION_KEYS_OLD]]:
    try:
        Fernet(_key.encode())
    except (ValueError, TypeError):
        raise RuntimeError(f"{_name} holds a value that is not a valid encryption key (it must be 44 characters of URL-safe base64). " + _KEY_HELP) from None
if FIELD_ENCRYPTION_KEY == derived_field_key(SECRET_KEY):
    raise RuntimeError("FIELD_ENCRYPTION_KEY is the key worked out from SECRET_KEY, so changing SECRET_KEY would make every restricted answer unreadable. "
                       "Make a separate key, keep this one in FIELD_ENCRYPTION_KEYS_OLD and run `manage.py rotate_field_key`.")
if "change-me" in (env("DATABASE_URL") or "") or "change-me" in (env("POSTGRES_PASSWORD") or ""):
    raise RuntimeError("POSTGRES_PASSWORD is still the placeholder from .env.example. Set a real database password before running in production.")
for _name in ("DB_APP_PASSWORD", "DB_OWNER_PASSWORD", "REDIS_PASSWORD"):
    if "change-me" in (env(_name) or ""):
        raise RuntimeError(f"{_name} is still the placeholder from .env.example. Set a real password before running in production "
                           "(letters and digits: openssl rand -hex 24).")

# Email that is printed, kept in memory or written to a file is not email: sign-in links, welcome links and letters would sit in the logs (kept for at least 180
# days) instead of reaching the person. So production refuses those backends unless a test stack says on purpose that it is not a real server.
# `manage.py check --deploy` warns (fcb.W005) when the override is on.
PRINTING_EMAIL_BACKENDS = ("django.core.mail.backends.console.EmailBackend", "django.core.mail.backends.locmem.EmailBackend",
                           "django.core.mail.backends.filebased.EmailBackend")
if EMAIL_BACKEND in PRINTING_EMAIL_BACKENDS and not env_bool("ALLOW_CONSOLE_EMAIL_IN_PRODUCTION", False):
    raise RuntimeError("EMAIL_BACKEND is a backend that only prints or stores email, so nobody would receive their sign-in links. Set EMAIL_BACKEND="
                       "django.core.mail.backends.smtp.EmailBackend and the mail relay settings in .env. A throwaway test "
                       "stack, or a trial without a mail relay yet, may set ALLOW_CONSOLE_EMAIL_IN_PRODUCTION=true: the links then appear in the server log.")

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_NAME = "__Host-fcb_session"
CSRF_COOKIE_NAME = "__Host-fcb_csrf"
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
TRUSTED_PROXY_COUNT = int(env("TRUSTED_PROXY_COUNT") or "1")
SECURE_HSTS_SECONDS = 60 * 60 * 24 * 365  # one year: browsers refuse plain HTTP for this site for a year after each visit
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("HSTS_INCLUDE_SUBDOMAINS", True)
# Preload means the browser makers ship the name inside the browser. They only take a whole registrable domain (du.ac.in), which
# belongs to the university, so this site cannot opt in by itself. Leave it off.
SECURE_HSTS_PRELOAD = False
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
# security.W021 asks for HSTS preload. See the comment above: the university owns the domain, so the check cannot be satisfied here.
SILENCED_SYSTEM_CHECKS = ["security.W021"]

# Admin pages (core/security.py): the Django admin is off unless asked for, and both admin areas want two-step sign-in.
DJANGO_ADMIN_ENABLED = env_bool("DJANGO_ADMIN_ENABLED", False)
ADMIN_REQUIRE_TWO_STEP = env_bool("ADMIN_REQUIRE_TWO_STEP", True)

STORAGES["staticfiles"] = {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"}

# Sessions are written to the database AND copied to the cache (Redis). A page load reads the copy, so the database is not asked about the
# session on every click; if Redis restarts or drops the key to make room, the session is read from the database and the person stays
# signed in. The database row is the truth, which is also why ending a person's sessions (core/services.py: session_version) needs nothing
# from Redis. Several web containers share both, so a person may land on any of them.
SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"

# Slow work (emails, letter and card PDFs) is queued in the database and done by the `worker` container, so a request returns at once.
# Without a worker the queue would only grow: set FCB_ASYNC_TASKS=0 on a server that runs no `worker` service (everything is then done
# inside the request, as on a laptop). Development, the tests and the Windows app always work that way.
FCB_ASYNC_TASKS = env_bool("FCB_ASYNC_TASKS", True) if env("FCB_ASYNC_TASKS") else True  # an empty value in .env means "on", not "off"

FCB["REQUIRE_TWO_STEP_FOR_STAFF"] = env_bool("REQUIRE_TWO_STEP_FOR_STAFF", True)
FCB["DEMO_MODE"] = env_bool("DEMO_MODE", False)
# Demo mode means accounts with a known password and one-click sign-in. .env.example has it on for laptops, so production refuses it
# unless a test stack (the load test, scripts/load/compose.load.yaml) says on purpose that it is not a real server.
if FCB["DEMO_MODE"] and not env_bool("ALLOW_DEMO_MODE_IN_PRODUCTION", False):
    raise RuntimeError("DEMO_MODE is on. It must be off on a real server: set DEMO_MODE=false in .env "
                       "(a throwaway test stack may also set ALLOW_DEMO_MODE_IN_PRODUCTION=true).")

# The erasure ledger lives in its own Docker volume (compose.prod.yaml), apart from the database and the backups (core/erasure_ledger.py).
ERASURE_LEDGER_PATH = env("ERASURE_LEDGER_PATH") or "/data/ledger/erasures.jsonl"  # an empty value in .env does not switch the ledger off

# Logs: JSON, one object per line, for everything except the FCB-SECURITY sign-in lines, which stay plain text so fail2ban can read them
# (core/logging.py). Development keeps the readable plain form from base.py.
LOGGING = production_logging(LOGGING)
