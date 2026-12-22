"""Settings shared by every environment.

Every value that differs between a laptop, the college server and AWS is read
from an environment variable. See `.env.example` for the full list.
"""
import os
from pathlib import Path

import dj_database_url

from core.crypto import derived_field_key

BASE_DIR = Path(__file__).resolve().parent.parent.parent


def env(key, default=None):
    return os.environ.get(key, default)


def env_bool(key, default=False):
    value = os.environ.get(key)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(key, default=""):
    return [item.strip() for item in os.environ.get(key, default).split(",") if item.strip()]


SECRET_KEY = env("SECRET_KEY", "dev-only-insecure-key-change-me-in-production")
# Older signing keys still accepted when checking a signature, comma separated. They let a planned SECRET_KEY change sign nobody
# out. Empty means none.
SECRET_KEY_FALLBACKS = env_list("SECRET_KEY_FALLBACKS", "")
DEBUG = env_bool("DEBUG", False)
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS", "")
SITE_URL = env("SITE_URL", "http://localhost:8000").rstrip("/")

# --- Applications ----------------------------------------------------------
# Order matters for templates: our apps come first so they can override others.
# Every folder in modules/ that has an apps.py is a feature module. Adding a
# feature is adding a folder (python manage.py startmodule <name>); switching one
# off at runtime is done in Settings > Modules without touching this file.
FCB_MODULES = sorted(
    f"modules.{folder.name}"
    for folder in (BASE_DIR / "modules").iterdir()
    if (folder / "apps.py").exists() and not folder.name.startswith("_")
) if (BASE_DIR / "modules").exists() else []

INSTALLED_APPS = [
    "core",
    "ui",
    "portals",
    *FCB_MODULES,
    "wagtail.contrib.redirects",
    "wagtail.sites",
    "modules.website.wagtail_users.UsersAppConfig",  # wagtail.users with its user list switched off
    "wagtail.snippets",
    "wagtail.contrib.settings",  # Settings screens in /cms/ (the Brand and media page, modules/website/brand_models.py)
    "wagtail.documents",
    "wagtail.images",
    "wagtail.search",
    "wagtail.admin",
    "wagtail",
    "modelcluster",
    "taggit",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "django_htmx",
]

MIDDLEWARE = [
    "core.health.HealthMiddleware",  # first: /healthz and /readyz answer before anything else looks at the request (core/health.py)
    "core.middleware.RequestIdMiddleware",  # second: every log line of a request carries its id (core/logging.py)
    # third, so it sees the answer of every middleware below it: a refused large upload is read to its end before the refusal is sent, or the
    # proxy turns the refusal into a 502 (core/middleware.py). It changes nothing for a body that was read.
    "core.middleware.UnreadBodyMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "core.security.SecurityHeadersMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "core.middleware.RequestContextMiddleware",
    "core.module_switch.ModuleSwitchMiddleware",  # a module switched off in Settings, Modules answers 404 (core/module_switch.py)
    "core.middleware.TwoStepMiddleware",
    "modules.privacy.middleware.NoticeMiddleware",
    "core.middleware.SessionTimeoutMiddleware",
    "core.security.AdminAreaMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "wagtail.contrib.redirects.middleware.RedirectMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.platform",
                "core.context_processors.csp",
                "modules.website.context_processors.public",
                "modules.website.context_processors.brand",
            ],
            "builtins": ["core.templatetags.core_tags", "ui.templatetags.ui_tags"],
        },
    }
]

# --- Database ---------------------------------------------------------------
# DATABASE_URL examples:
#   postgres://fcb:secret@pgbouncer:6432/fcb   (Docker on the college server: through PgBouncer, see compose.prod.yaml)
#   postgres://fcb:secret@db:5432/fcb          (straight to PostgreSQL: a laptop, or AWS RDS without a pooler)
#   sqlite:///db.sqlite3                       (quick local try-out)
# PgBouncer runs in TRANSACTION pooling mode: a database connection is lent to a request for the length of one transaction only, so
# a few dozen real connections serve thousands of people. That mode rules out anything that lives longer than a transaction in
# one connection, so three settings below keep the application inside it:
#   DISABLE_SERVER_SIDE_CURSORS   a server-side cursor (QuerySet.iterator() on PostgreSQL) is session state; the rows are read in
#                                 chunks instead. Harmless without a pooler.
#   CONN_MAX_AGE (default 60)     a worker thread keeps its connection to PgBouncer for up to a minute instead of reconnecting for
#                                 every request. That connection is to PgBouncer, not to PostgreSQL: it holds no server connection
#                                 between transactions, so keeping it costs next to nothing, and reconnecting costs a login each time.
#   CONN_HEALTH_CHECKS            before a request reuses a kept connection Django checks it still answers, so a PgBouncer restart
#                                 or an idle timeout never shows a visitor an error page; Django opens a new connection instead.
# Prepared statements are also session state; Django 5.2 with psycopg 3 does not use them unless OPTIONS asks for it, and nothing here does.
# Nothing in the project keeps state in a PostgreSQL session: the only lock is pg_advisory_xact_lock (the audit chain), which ends with
# its transaction; there is no LISTEN, no SET of a session variable, no temporary table and no server-side cursor. A new feature must keep it that way.
DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=int(env("CONN_MAX_AGE") or "60"),
        conn_health_checks=True,
        disable_server_side_cursors=True,
    )
}
# Used only to apply migrations (the entrypoint runs `migrate` with it). Migrations that create triggers or lock tables want a plain
# session, which a transaction pooler does not give, so `migrate` goes straight to PostgreSQL. Empty means DATABASE_URL is used.
DIRECT_DATABASE_URL = env("DIRECT_DATABASE_URL", "")
# A relative SQLite file name (sqlite:///db.sqlite3) means "inside the project folder", not "inside whatever folder the
# command was run from". Without this, running from another place would quietly start a second, empty database.
_default_db = DATABASES["default"]
if str(_default_db.get("ENGINE", "")).endswith("sqlite3") and _default_db.get("NAME") not in (None, "", ":memory:"):
    if not os.path.isabs(str(_default_db["NAME"])):
        _default_db["NAME"] = str(BASE_DIR / _default_db["NAME"])
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Accounts ---------------------------------------------------------------
AUTH_USER_MODEL = "core.User"
LOGIN_URL = "core:login"
LOGIN_REDIRECT_URL = "portals:home"
LOGOUT_REDIRECT_URL = "/"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]
SESSION_COOKIE_AGE = 60 * 60 * 12  # 12 hours

# --- Sign-in protection and sessions ---------------------------------------
# Proxies in front of the app that are trusted to write X-Forwarded-For. 0 means none: only the connection's own address is used.
# Production has one (Caddy), so prod.py defaults this to 1. Never set it higher than the real number: anyone can forge entries on the left.
TRUSTED_PROXY_COUNT = int(env("TRUSTED_PROXY_COUNT") or "0")

# The cache holds rate limits and lockouts, the module switches and a few short-lived page results. Several web processes must share one
# (Redis); without REDIS_URL each counts alone. Every key the application sets carries a timeout (the default is five minutes and nobody
# passes timeout=None: core/tests/test_cache_keys.py checks), and Redis itself is told to drop the least recently used keys when its memory
# is full (compose.prod.yaml: REDIS_MAXMEMORY, allkeys-lru). So a counter can be evicted under memory pressure. That only starts the
# count again for that address or account, which is the same as the window having ended, and it never signs anybody in or out: sessions are
# also kept in the database (prod.py, SESSION_ENGINE), and Redis is only their fast copy. The socket timeouts keep a stuck Redis from
# holding every web thread: a call that cannot finish in two seconds fails instead.
REDIS_URL = env("REDIS_URL", "")
if REDIS_URL:
    CACHES = {"default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL, "KEY_PREFIX": "fcb", "TIMEOUT": 300,
        "OPTIONS": {"socket_connect_timeout": 2, "socket_timeout": 2, "health_check_interval": 30},
    }}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "TIMEOUT": 300}}

# Every limit is "limit" events within "seconds". Failure policies (login_*, two_step) lock for "lock_seconds" once "limit" is reached;
# the others refuse the next use. core/ratelimit.py reads these.
FCB_RATE_LIMITS = {
    "login_ip": {"limit": 20, "seconds": 15 * 60, "lock_seconds": 15 * 60},       # failed sign-ins from one address
    "login_account": {"limit": 10, "seconds": 15 * 60, "lock_seconds": 15 * 60},  # failed sign-ins for one typed email
    "two_step": {"limit": 5, "seconds": 15 * 60, "lock_seconds": 15 * 60},        # wrong two-step codes for one account
    "reset_ip": {"limit": 5, "seconds": 60 * 60},                                 # password reset requests per address
    "reset_email": {"limit": 3, "seconds": 60 * 60},                              # password reset requests per email
    "token_ip": {"limit": 20, "seconds": 60 * 60, "lock_seconds": 60 * 60},       # bad welcome or reset links per address
    "demo_ip": {"limit": 30, "seconds": 15 * 60},                                 # demo one-click sign-ins per address
}

# LockoutBackend refuses to check a password while the address or account is locked, whatever asks (the sign-in page, or any authenticate() call).
AUTHENTICATION_BACKENDS = ["core.backends.LockoutBackend", "django.contrib.auth.backends.ModelBackend"]

# Signing out after silence, and after a fixed total time. core.middleware.SessionTimeoutMiddleware enforces them.
SESSION_IDLE_MINUTES = int(env("SESSION_IDLE_MINUTES") or "120")
SESSION_IDLE_MINUTES_STAFF = int(env("SESSION_IDLE_MINUTES_STAFF") or "30")  # office staff, Dean, super admin, website editor
SESSION_ABSOLUTE_HOURS = int(env("SESSION_ABSOLUTE_HOURS") or "12")
# How long before a sign-out the page warns the person (a dialog with "Stay signed in", ui/static/ui/js/session-warning.js; WCAG 2.2.1). Advice only:
# it changes none of the limits above, and the server still ends the session when its limit is reached.
SESSION_WARNING_SECONDS = int(env("SESSION_WARNING_SECONDS") or "120")

# Google sign-in for university Google accounts. It is on only when the client
# id, the secret AND at least one allowed domain are set. Domains are exact (du.ac.in does not allow sub.du.ac.in), comma separated.
GOOGLE_OIDC_CLIENT_ID = env("GOOGLE_OIDC_CLIENT_ID", "")
GOOGLE_OIDC_CLIENT_SECRET = env("GOOGLE_OIDC_CLIENT_SECRET", "")
GOOGLE_ALLOWED_DOMAINS = [domain.lower() for domain in env_list("GOOGLE_ALLOWED_DOMAINS", "")]

# Passkeys (core/passkeys.py). Empty means: the relying party id is the host of SITE_URL and the expected origin is SITE_URL itself.
# Locally use http://localhost:8000: a passkey cannot be made for an address such as 127.0.0.1.
WEBAUTHN_RP_ID = env("WEBAUTHN_RP_ID", "")
WEBAUTHN_ORIGIN = env("WEBAUTHN_ORIGIN", "").rstrip("/")
WEBAUTHN_RP_NAME = "FCB Digital Campus"

# More limits, kept apart from the dict above (core/ratelimit.py counts them in the same way):
#   google_ip            Google sign-in callbacks from one address (every callback counts, good or bad): the next one is refused
#   passkey_ip           passkey challenges asked for from one address: the next one is refused
#   passkey_fail_ip      refused passkeys from one address: that address cannot use a passkey for 15 minutes
#   passkey_fail_account refused passkeys for one account: that account cannot use a passkey for 15 minutes
# The two passkey_fail limits lock ONLY passkeys. A fumbled passkey never stops the password and the code from working.
FCB_RATE_LIMITS.update({
    "google_ip": {"limit": 20, "seconds": 15 * 60},
    "passkey_ip": {"limit": 100, "seconds": 15 * 60},
    "passkey_fail_ip": {"limit": 20, "seconds": 15 * 60, "lock_seconds": 15 * 60},
    "passkey_fail_account": {"limit": 10, "seconds": 15 * 60, "lock_seconds": 15 * 60},
})
# Wrong class codes typed by one student (attendance self check-in): after 5 in 10 minutes the student cannot try again for 10 minutes. The code has four digits.
FCB_RATE_LIMITS["check_in"] = {"limit": 5, "seconds": 10 * 60, "lock_seconds": 10 * 60}

# How long the one-time account links live (core/tokens.py, core/account_requests.py). The sign-in link emailed to a new person works once and
# for this many days; a confirmation link for a new sign-in email works for its own number of days; a request for a two-step reset or an
# email change is dropped when nobody has decided it within its days.
INVITE_LINK_DAYS = int(env("INVITE_LINK_DAYS") or "7")
EMAIL_CHANGE_LINK_DAYS = int(env("EMAIL_CHANGE_LINK_DAYS") or "3")
ACCOUNT_REQUEST_DAYS = int(env("ACCOUNT_REQUEST_DAYS") or "7")

# Personal data rights (DPDP Act 2023, modules/privacy). A request about a person's data gets this many days to be answered (the target the notice
# publishes). The hard limit of 90 days is shown to the data protection officer and is not a setting. DATA_PROTECTION_CONTACT is the contact shown on
# the privacy notice, My data and the footer: who to ask, how to reach them. Empty shows "The department will name its data protection contact before launch."
RIGHTS_REQUEST_DAYS = int(env("RIGHTS_REQUEST_DAYS") or "30")
DATA_PROTECTION_CONTACT = env("DATA_PROTECTION_CONTACT", "")

# --- Background work -----------------------------------------------------------
# True: emails and letter PDFs are queued and the `worker` container does them (core/outbox.py, core/management/commands/run_worker.py).
# False: they are done at once, inside the request. prod.py turns it on; development, the tests and the Windows app leave it off.
FCB_ASYNC_TASKS = env_bool("FCB_ASYNC_TASKS", False)

# --- Language and time ------------------------------------------------------
LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

# --- Files ------------------------------------------------------------------
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"] if (BASE_DIR / "static").exists() else []
MEDIA_URL = "/media/"
# Folders from the environment may be written relative (./media): that means inside the project folder, so the same
# value works wherever the project lives. An absolute value (/data/media in Docker) is used as it is.
MEDIA_ROOT = BASE_DIR / env("MEDIA_ROOT", "media")
# Private uploads (receipts, certificates, profile documents) never sit under
# MEDIA_ROOT. They are streamed by core.views.stored_file after a permission check.
PRIVATE_MEDIA_ROOT = BASE_DIR / env("PRIVATE_MEDIA_ROOT", "private_media")
# Where `python manage.py backup` puts its zip files. Nothing in there is ever deleted by the system.
BACKUP_DIR = BASE_DIR / env("BACKUP_DIR", "backups")
# The erasure ledger: one line (account number, date, reason code) for every person who is anonymised, kept in a file outside the database and outside
# the backups, so that `manage.py reapply_erasures` can anonymise them again after a restore (core/erasure_ledger.py). Empty means no ledger
# (development and the tests); production sets /data/ledger/erasures.jsonl, a Docker volume of its own.
ERASURE_LEDGER_PATH = env("ERASURE_LEDGER_PATH", "")
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
# Uploaded files are readable by the web server's user and its group only; folders are not open to everyone.
FILE_UPLOAD_PERMISSIONS = 0o640
FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o750
# Folders a letter or card PDF may load fonts and images from (see core/pdf.py). Anything outside them is refused.
PDF_ALLOWED_DIRS = [BASE_DIR / "ui" / "static" / "ui" / "fonts", BASE_DIR / "ui" / "static" / "ui" / "img"]

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# --- Email ------------------------------------------------------------------
EMAIL_BACKEND = env("EMAIL_BACKEND") or "django.core.mail.backends.console.EmailBackend"  # an empty value in .env means the default, not "no backend"
EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
# Seconds the mail server gets to answer before the worker gives up on one message (it is tried again later). Without it a mail server that
# accepts the connection and then says nothing would hold the worker for ever.
EMAIL_TIMEOUT = int(env("EMAIL_TIMEOUT") or "20")
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "FCB Digital Campus <no-reply@commerce.example>")

# --- Wagtail (public website editor) -----------------------------------------
WAGTAIL_SITE_NAME = "Faculty of Commerce and Business"
WAGTAILADMIN_BASE_URL = SITE_URL
WAGTAILDOCS_EXTENSIONS = ["pdf", "docx", "xlsx", "pptx", "csv", "txt", "zip"]
# Documents download, except a PDF, which opens in the browser. Wagtail also sends nosniff and a no-content CSP with each one.
WAGTAILDOCS_INLINE_CONTENT_TYPES = ["application/pdf"]
WAGTAILSEARCH_BACKENDS = {"default": {"BACKEND": "wagtail.search.backends.database"}}
WAGTAIL_ENABLE_UPDATE_CHECK = False
WAGTAILADMIN_LOGIN_URL = "/accounts/login/"
WAGTAIL_FRONTEND_LOGIN_URL = "/accounts/login/"
# No "svg": an SVG picture can carry script. Wagtail also checks that the extension matches the real format.
WAGTAILIMAGES_EXTENSIONS = ["jpg", "jpeg", "png", "webp"]
# Picture limits, one set for every upload. A huge picture is refused with a plain sentence
# that says the limit. IMAGE_MAX_PIXELS is the most pixels (width times height) any uploaded picture may have, 40 megapixels by default:
# a 12 megapixel phone photo is far below it, while a "decompression bomb" (a small file that unpacks to a vast picture) is far above it.
# PHOTO_MAX_MB is the largest photo of a person (faculty profile photo, or a student's photo in the Profile Builder), 5 MB by default.
# IMAGE_LIBRARY_MAX_MB is the largest picture an editor may put in the website image library (logos, banners, gallery), 10 MB by default.
IMAGE_MAX_PIXELS = int(env("IMAGE_MAX_PIXELS", "40000000") or "40000000")
PHOTO_MAX_MB = int(env("PHOTO_MAX_MB", "5") or "5")
IMAGE_LIBRARY_MAX_MB = int(env("IMAGE_LIBRARY_MAX_MB", "10") or "10")
WAGTAILIMAGES_MAX_UPLOAD_SIZE = IMAGE_LIBRARY_MAX_MB * 1024 * 1024
WAGTAILIMAGES_MAX_IMAGE_PIXELS = IMAGE_MAX_PIXELS
WAGTAIL_I18N_ENABLED = False

# --- Security helpers ---------------------------------------------------------
# Restricted profile fields (category, disability, Aadhaar, bank) and the two-step secrets are encrypted with this key. Back it up safely:
# losing it makes them unreadable. Empty here (development, the tests) means a key worked out from SECRET_KEY; production refuses that
# (config/settings/prod.py) because changing SECRET_KEY would then destroy the data.
FIELD_ENCRYPTION_KEY = env("FIELD_ENCRYPTION_KEY") or derived_field_key(SECRET_KEY)
# Earlier keys that may still open data they encrypted, comma separated, newest first. Only for replacing a key: add the old one here, put the new one
# in FIELD_ENCRYPTION_KEY, run `manage.py rotate_field_key`, then remove the old one. Empty means none.
FIELD_ENCRYPTION_KEYS_OLD = env_list("FIELD_ENCRYPTION_KEYS_OLD", "")

# --- Security headers and admin pages ------------------------------------------
# Headers and the two content security policies are built by core/security.py.
# EXTRA hosts a public page may show inside a frame, for example "https://www.google.com". Empty (the default) adds none. The two privacy-friendly
# video hosts (YouTube's no-cookie player and Vimeo's player) are always allowed: they are fixed in core/security.py (EMBED_HOSTS) because the
# click-to-load video slots need them and nothing else.
CSP_FRAME_SRC = env_list("CSP_FRAME_SRC", "")
# The largest video file an editor may upload in the website editor, in megabytes (modules/website/media_checks.py). The proxy must accept a body this
# large: docker/Caddyfile allows 60 MB for /cms/, so raise both together.
VIDEO_MAX_MB = int(env("VIDEO_MAX_MB", "50") or "50")
# True sends the policy as Content-Security-Policy-Report-Only: the browser reports problems but blocks nothing. For a first trial only.
CSP_REPORT_ONLY = env_bool("CSP_REPORT_ONLY", False)
X_FRAME_OPTIONS = "DENY"  # nobody may show this site inside a frame (the page editor's own preview sets SAMEORIGIN for itself)
# The Django admin (/django-admin/) is for the maintainer only. Production turns it off unless DJANGO_ADMIN_ENABLED=1.
DJANGO_ADMIN_ENABLED = env_bool("DJANGO_ADMIN_ENABLED", True)
# Two-step sign-in is required for /django-admin/ and /cms/ when this is on. Production turns it on by default.
ADMIN_REQUIRE_TWO_STEP = env_bool("ADMIN_REQUIRE_TWO_STEP", False)
# Optional: only these networks (CIDR, comma separated, e.g. "10.0.0.0/8,203.0.113.7/32") may reach /django-admin/ and /cms/. Empty: no limit.
ADMIN_ALLOWED_NETWORKS = env_list("ADMIN_ALLOWED_NETWORKS", "")
# The page editor must not be a second way to manage accounts: passwords are set and reset on the site's own pages only, and the
# editor's own user list is switched off (modules/website/wagtail_users.py). No profile pictures are fetched from Gravatar. The sign-in email is
# an account matter too: /cms/account/ must not let anyone (a super user included) change it, because that change writes no audit row and would let
# someone take over an account through a password reset. An email changes only through the site's own request and approval (core/email_change.py).
WAGTAIL_PASSWORD_MANAGEMENT_ENABLED = WAGTAIL_PASSWORD_RESET_ENABLED = WAGTAILUSERS_PASSWORD_ENABLED = False
WAGTAIL_EMAIL_MANAGEMENT_ENABLED = False
WAGTAIL_GRAVATAR_PROVIDER_URL = None
# /.well-known/security.txt (core/views_public.py). Empty contact: "mailto:" plus FCB["WEBSITE_EMAIL"]. Empty expiry: one year from the request.
SECURITY_CONTACT = env("SECURITY_CONTACT", "")
SECURITY_TXT_EXPIRES = env("SECURITY_TXT_EXPIRES", "")

# --- Platform settings ---------------------------------------------------------
FCB = {
    "INSTITUTION": "Faculty of Commerce and Business",
    "DEPARTMENT": "Department of Commerce",
    "UNIVERSITY": "University of Delhi",
    "ADDRESS": "Delhi School of Economics Campus, University of Delhi, Delhi 110007",
    "OFFICE_EMAIL": "office@commerce.example",
    "WEBSITE_EMAIL": "website@commerce.example",
    # Minimum attendance before a student is flagged. Set by department policy.
    "ATTENDANCE_MIN_PERCENT": int(env("ATTENDANCE_MIN_PERCENT", "75")),
    # How long a pending hall request holds its slot before it lapses.
    "BOOKING_HOLD_HOURS": int(env("BOOKING_HOLD_HOURS", "48")),
    # Internal assessment is shown out of this many marks (components are weighted to it).
    "INTERNAL_MAX_MARKS": int(env("INTERNAL_MAX_MARKS", "30")),
    # Office, Dean and admin accounts must set up two-step sign-in when this is on.
    "REQUIRE_TWO_STEP_FOR_STAFF": env_bool("REQUIRE_TWO_STEP_FOR_STAFF", False),
    "DEMO_MODE": env_bool("DEMO_MODE", False),
    # The worker (`manage.py run_worker`) looks for waiting work every WORKER_INTERVAL_SECONDS (straight away again when it had a full batch).
    "WORKER_INTERVAL_SECONDS": float(env("WORKER_INTERVAL_SECONDS") or "5"),
    # Emails sent in one pass of the worker, and the tries one email gets (a failed try waits 1, 5, 30 minutes... before the next) before it is marked failed.
    "EMAIL_BATCH": int(env("EMAIL_BATCH") or "50"),
    "EMAIL_MAX_ATTEMPTS": int(env("EMAIL_MAX_ATTEMPTS") or "5"),
    # Tries for one letter or card sheet whose PDF failed for a reason that may pass (a full disk, a busy server) before it goes back to the office.
    "DOCUMENT_MAX_ATTEMPTS": int(env("DOCUMENT_MAX_ATTEMPTS") or "3"),
    # `run_jobs --every` runs the scheduled jobs this often. Only one jobs loop runs them at a time (core/leases.py): the lease lasts this long
    # after a run starts, and JOBS_LEASE_SECONDS at most while a run is in progress.
    "JOBS_INTERVAL_SECONDS": int(env("JOBS_INTERVAL_SECONDS") or "300"),
    "JOBS_LEASE_SECONDS": int(env("JOBS_LEASE_SECONDS") or "900"),
    # Sign-in links go out in the background (core/invitations.py): at most this many each time `run_jobs` runs (every five minutes in production).
    "INVITES_PER_RUN": int(env("INVITES_PER_RUN", "200")),
    # A link that could not be sent is tried again until it has had this many attempts, then it is marked failed.
    "INVITE_MAX_ATTEMPTS": int(env("INVITE_MAX_ATTEMPTS", "3")),
    # A student whose batch has ended keeps the account this many days, then it is switched off (modules/people/graduates.py).
    "GRADUATE_GRACE_DAYS": int(env("GRADUATE_GRACE_DAYS", "90")),
    # The student is emailed this many days before the account is switched off.
    "OFFBOARD_NOTICE_DAYS": int(env("OFFBOARD_NOTICE_DAYS", "14")),
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    "loggers": {
        "django.db.backends": {"level": "WARNING"},
        # PDF rendering and the page editor are chatty at INFO; keep their warnings only.
        "fontTools": {"level": "WARNING"},
        "weasyprint": {"level": "ERROR"},
        "wagtail": {"level": "WARNING"},
        # Wagtail 7.4 queues its search and reference updates through django-tasks, which writes two INFO lines for every task (RUNNING, SUCCESSFUL)
        # on each save of a page, picture or document in the website editor. Keep the warnings only.
        "django_tasks": {"level": "WARNING"},
        # One line per failed sign-in, lockout or refusal, in a fixed format that fail2ban can read.
        "fcb.security": {"level": "WARNING"},
    },
}

# How long personal data is kept (core/retention.py). Empty means the shipped schedule. A change is "permanent", or {"years": n} for a rule counted in
# years, or {"days": n} for a rule counted in days after the account is switched off, for example {"fees": {"years": 10}, "contact_details": {"days": 400}}.
# The scheduled job only LISTS what is past its period for the data protection officer; it never deletes or anonymises.
FCB_RETENTION = {}
