"""System checks for a real server. Run them with: python manage.py check --deploy"""
import os

from cryptography.fernet import Fernet
from django.conf import settings
from django.core import checks
from django.db import connections

from .crypto import derived_field_key
from .erasure_ledger import ledger_path


@checks.register("deploy", deploy=True)
def rate_limits_need_a_shared_cache(app_configs, **kwargs):
    """Warn (fcb.W001) when the site runs with DEBUG off and the cache is the memory of one process.

    Rate limits and lockouts are counted in the cache. With a web server that runs several processes, each would count on its
    own and an attacker would get a fresh allowance from every one of them.
    """
    backend = settings.CACHES.get("default", {}).get("BACKEND", "")
    if settings.DEBUG or not backend.endswith("LocMemCache"):
        return []
    return [
        checks.Warning(
            "Rate limits and lockouts are kept per process. Set REDIS_URL.",
            hint="Run Redis next to the site and set REDIS_URL, for example redis://redis:6379/0.",
            id="fcb.W001",
        )
    ]


@checks.register("deploy", deploy=True)
def the_erasure_ledger_must_be_writable(app_configs, **kwargs):
    """Warn (fcb.W002) when an erasure ledger is set up (ERASURE_LEDGER_PATH) but its folder or file cannot be written.

    Without it nobody could be anonymised (the program refuses, so an erasure cannot be lost in a restore without being noticed), so the server
    team should learn at deploy time, not on the day a person asks. Nothing is created by the check. No ledger set up: no warning."""
    path = ledger_path()
    if path is None:
        return []
    folder_ok = path.parent.is_dir() and os.access(path.parent, os.W_OK)
    file_ok = not path.exists() or os.access(path, os.W_OK)
    if folder_ok and file_ok:
        return []
    return [
        checks.Warning(
            "The erasure ledger cannot be written, so nobody can be anonymised until it can.",
            hint="Mount the ledger volume (compose.prod.yaml: ledger at /data/ledger) and make it writable by the web user, or fix ERASURE_LEDGER_PATH.",
            id="fcb.W002",
        )
    ]


@checks.register("deploy", deploy=True)
def staff_need_two_step_sign_in(app_configs, **kwargs):
    """Warn (fcb.W003) when a real server lets office staff, the Dean and the admins sign in without a two-step code.

    `.env.example` turns the rule off for laptops; a copy of it on a server would quietly turn it off there too."""
    if settings.DEBUG or settings.FCB.get("REQUIRE_TWO_STEP_FOR_STAFF", True):
        return []
    return [
        checks.Warning(
            "Staff can sign in without a two-step code (REQUIRE_TWO_STEP_FOR_STAFF is off).",
            hint="Set REQUIRE_TWO_STEP_FOR_STAFF=true in .env on the server.",
            id="fcb.W003",
        )
    ]


@checks.register("deploy", deploy=True)
def the_encryption_key_must_be_its_own_value(app_configs, **kwargs):
    """Warn (fcb.W004) when FIELD_ENCRYPTION_KEY is not a valid key or is the one worked out from SECRET_KEY, on a site that is not in debug mode.

    Restricted answers and two-step secrets are encrypted with it. The worked-out key changes when SECRET_KEY changes (a leak, a leaver, a rotation)
    and everything encrypted with it becomes unreadable for ever. Production settings already refuse to start in that state; this catches a site run with
    other settings. The key itself is never shown."""
    if settings.DEBUG:
        return []
    key = settings.FIELD_ENCRYPTION_KEY
    try:
        Fernet(key.encode())
    except (ValueError, TypeError):
        return [checks.Warning("FIELD_ENCRYPTION_KEY is not a valid encryption key.", hint="Make one with Fernet.generate_key().", id="fcb.W004")]
    if key == derived_field_key(settings.SECRET_KEY):
        return [checks.Warning(
            "FIELD_ENCRYPTION_KEY is worked out from SECRET_KEY: changing SECRET_KEY would make every restricted answer and two-step secret unreadable.",
            hint="Make a separate key, keep this one in FIELD_ENCRYPTION_KEYS_OLD and run manage.py rotate_field_key.",
            id="fcb.W004",
        )]
    return []


@checks.register("deploy", deploy=True)
def email_must_leave_the_server(app_configs, **kwargs):
    """Warn (fcb.W005) when a site that is not in debug mode would print, keep in memory or write to a file the email it sends.

    Sign-in links, welcome links and letters would then sit in the server log instead of reaching the person. Production settings refuse this unless
    ALLOW_CONSOLE_EMAIL_IN_PRODUCTION=true says on purpose that it is a test stack; this warns while that override is on, and on other settings."""
    printing = ("console", "locmem", "filebased")
    if settings.DEBUG or settings.EMAIL_BACKEND.rsplit(".", 2)[-2] not in printing:
        return []
    return [checks.Warning(
        "Email is only printed or stored (EMAIL_BACKEND), so nobody receives their sign-in links, and the links can be read in the server log.",
        hint="Set EMAIL_BACKEND to the SMTP backend (as .env.example shows) and the mail relay settings in .env.",
        id="fcb.W005",
    )]


@checks.register("deploy", deploy=True)
def the_application_must_not_be_a_database_superuser(app_configs, databases=None, **kwargs):
    """Warn (fcb.W006) when the application connects to PostgreSQL as a superuser. Runs only with `manage.py check --deploy --database default`.

    A superuser can switch off the trigger that keeps the audit log append-only, so a flaw in the application could rewrite the log. The application
    should use the limited login. SQLite has no such thing: no warning."""
    found = []
    for alias in databases or []:
        connection = connections[alias]
        if connection.vendor != "postgresql":
            continue
        with connection.cursor() as cursor:
            cursor.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            row = cursor.fetchone()
        if row and row[0]:
            found.append(checks.Warning(
                f"The application connects to database '{alias}' as a PostgreSQL superuser, who can switch off the audit log's protection.",
                hint="Use the fcb_app login for DATABASE_URL and fcb_owner for DIRECT_DATABASE_URL.",
                id="fcb.W006",
            ))
    return found
