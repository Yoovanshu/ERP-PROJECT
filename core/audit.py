"""Write to the audit log from anywhere, and the small tools around it.

    audit.log("update", student, summary="Phone changed", changes=audit.diff({"phone": old}, {"phone": new}))

The log is append only and chained. Rows are added one at a time through `log` (or `AuditEvent.save`),
which calls `seal` to chain the new row to the one before it. Nothing else may add rows: `bulk_create`, `update` and `delete` on
`AuditEvent.objects` are refused. The daily check and the anchors live in `core/audit_verify.py`; `anchor_job` here is the entry
point the scheduler runs.
"""
import datetime
import decimal
import ipaddress
import json
import uuid

from django.conf import settings
from django.db import connections, models, router

from .audit_hash import event_hash, fields_of  # noqa: F401  event_hash is part of this module's public face
from .middleware import get_current_request
from .models import AuditEvent, AuditLogError  # noqa: F401  AuditLogError is re-exported for callers and tests

# Two writers must not read the same "latest hash" and both chain to it. On PostgreSQL every insert first takes this advisory lock
# (held until the transaction ends). The number is arbitrary but fixed.
AUDIT_LOCK_KEY = 0x46434241554400


def _valid_address(value):
    """The address in its standard written form, or None when `value` is not an IPv4 or IPv6 address."""
    try:
        return str(ipaddress.ip_address((value or "").strip()))[:45]
    except ValueError:
        return None


def client_ip(request):
    """The visitor's address, as far as it can be trusted.

    `settings.TRUSTED_PROXY_COUNT` says how many proxies in front of the app write X-Forwarded-For. With 0, only the address of
    the connection (REMOTE_ADDR) counts, because anyone can send a header of their own. With n above 0, the entry n places from
    the right is used: each trusted proxy adds one entry on the right, so everything further left may be forged. A header with
    fewer than n entries, or an entry that is not an address, falls back to REMOTE_ADDR. Returns None when nothing usable exists.
    """
    if request is None:
        return None
    remote = _valid_address(request.META.get("REMOTE_ADDR"))
    trusted = int(getattr(settings, "TRUSTED_PROXY_COUNT", 0) or 0)
    if trusted > 0:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        parts = [part.strip() for part in forwarded.split(",")] if forwarded else []
        if len(parts) >= trusted:
            return _valid_address(parts[-trusted]) or remote
    return remote


def client_network(request):
    """The key the sign-in and request limits count a visitor under: the address, but for IPv6 the whole /64 network.

    One home or office connection usually owns a whole /64 (2^64 addresses), so counting the full address would let one visitor
    start again with a new address on every request. IPv4 addresses are kept whole. Returns None when there is no usable address.
    The log lines and the audit trail keep the full address (`client_ip`).
    """
    address = client_ip(request)
    if address and ":" in address:
        try:
            return str(ipaddress.ip_network(f"{address}/64", strict=False))
        except ValueError:
            return address
    return address


def log(action, obj=None, summary="", changes=None, actor=None, anonymous=False):
    """Record an action. `actor` defaults to whoever is signed in on the current request.
    `anonymous=True` records neither the person nor their IP address (anonymous grievances).

    `changes` is for before and after values: build it with `audit.diff(before, after)`, never by hand, and never put a restricted
    value in it (see `diff`). The event is chained to the log in the same transaction (`seal`)."""
    request = get_current_request()
    if anonymous:
        actor, request = None, None
    elif actor is None and request is not None and getattr(request, "user", None) is not None:
        if request.user.is_authenticated:
            actor = request.user
    return AuditEvent.objects.create(
        actor=actor,
        action=action,
        object_type=obj._meta.label if obj is not None else "",
        object_id=str(obj.pk) if obj is not None else "",
        summary=(summary or (str(obj) if obj is not None else ""))[:255],
        changes=changes or {},
        ip=client_ip(request),
    )


ROUTINE_WINDOW = datetime.timedelta(hours=1)


def seen_recently(actor, action, obj, window):
    """True when `actor` already left an audit entry of this `action` about `obj` less than `window` (a timedelta) ago.

    The throttle behind every "routine" view that would otherwise write a row each time a page loads (a roster of photos, a student's contact details)."""
    from django.utils import timezone

    return AuditEvent.objects.filter(actor=actor, action=action, object_type=obj._meta.label, object_id=str(obj.pk), at__gte=timezone.now() - window).exists()


def log_routine(action, obj, summary="", changes=None, actor=None, window=None):
    """Like `log`, for a view people open all the time: writes nothing when the same person already left the same kind of entry about the same
    object within `window` (`ROUTINE_WINDOW`, an hour). Returns the new event, or None when one was already there. The summary must never hold a personal value."""
    request = get_current_request()
    who = actor if actor is not None else (request.user if request is not None and getattr(request, "user", None) is not None
                                           and request.user.is_authenticated else None)
    if who is not None and seen_recently(who, action, obj, window or ROUTINE_WINDOW):
        return None
    return log(action, obj, summary=summary, changes=changes, actor=who)


# --- the chain ----------------------------------------------------------------------------------------------------------------------

def _take_the_write_lock(using):
    """Make sure no other writer can read the latest hash until this transaction ends. Must run inside `transaction.atomic`.

    PostgreSQL: a transaction-level advisory lock. SQLite: an update that matches no row, which still takes the database's one
    write lock, so a second writer waits here until the first has committed."""
    connection = connections[using or router.db_for_write(AuditEvent)]
    with connection.cursor() as cursor:
        if connection.vendor == "postgresql":
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [AUDIT_LOCK_KEY])
        elif connection.vendor == "sqlite":
            # The table name comes from the model, never from a visitor.
            cursor.execute(f"UPDATE {AuditEvent._meta.db_table} SET id = id WHERE 0")  # nosec B608


def seal(event, using=None):
    """Chain a NEW event to the log: read the hash of the latest event (under the write lock), then set `prev_hash` and `hash`.

    Called by `AuditEvent.save` inside the same transaction as the insert, so two events can never share one predecessor.
    `changes` is first passed through JSON, so the hash is taken over exactly what the database will hold. Returns the event."""
    _take_the_write_lock(using)
    latest = AuditEvent.objects.using(using).order_by("-id").values_list("hash", flat=True).first()
    event.changes = json.loads(json.dumps(event.changes if event.changes is not None else {}, default=str))
    event.prev_hash = latest or ""
    event.hash = event_hash(fields_of(event), event.prev_hash)
    return event


# --- before and after values --------------------------------------------------------------------------------------------------------

# A field whose name contains one of these words is never written in clear text: only the fact that it changed is kept.
HIDDEN_WORDS = ("password", "secret", "token", "otp", "restricted", "aadhaar", "bank", "blob", "disability", "pwbd", "category")
HIDDEN = "[hidden]"


def _json_safe(value):
    """A value the audit log can hold: dates as ISO text, Decimals and UUIDs as text, a model row as its primary key, sets as lists."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, (decimal.Decimal, uuid.UUID)):
        return str(value)
    if hasattr(value, "_meta") and hasattr(value, "pk"):
        return _json_safe(value.pk)
    if isinstance(value, models.QuerySet):  # a many-to-many choice: the primary keys, in a fixed order
        return sorted((_json_safe(pk) for pk in value.values_list("pk", flat=True)), key=str)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted((_json_safe(item) for item in value), key=str)
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if hasattr(value, "name") and hasattr(value, "storage"):  # a file field's value: keep the name, never the bytes
        return value.name
    return str(value)


def _is_hidden(key, hide):
    lowered = str(key).lower()
    return key in hide or any(word in lowered for word in HIDDEN_WORDS)


def diff(before, after, hide=()):
    """What changed between two dicts, ready for `audit.log(..., changes=...)`: {"before": {...}, "after": {...}}.

    Only keys whose value differs are listed. A key missing on one side is left out of that side (a created row has an empty
    "before"; a removed key has no "after"). Values are made JSON-safe: dates and times as ISO text, Decimals and UUIDs as text,
    model rows as their primary key, querysets as a sorted list of keys, sets as sorted lists.

    RESTRICTED VALUES NEVER GO IN CLEAR TEXT. The log is readable by every office role, the Dean and the platform admin, and it
    cannot be corrected, so a value written here stays for good. A key whose name contains "password", "secret", "token", "otp",
    "restricted", "aadhaar", "bank", "blob", "disability", "pwbd" or "category", or a key named in `hide`, is written as "[hidden]" on both
    sides: the log shows that the field changed, not what it held. Use this helper instead of building `changes` by hand."""
    old = {key: _json_safe(value) for key, value in (before or {}).items()}
    new = {key: _json_safe(value) for key, value in (after or {}).items()}
    changed = sorted(key for key in set(old) | set(new) if (key in old) != (key in new) or old.get(key) != new.get(key))
    out = {"before": {}, "after": {}}
    for key in changed:
        for side, source in (("before", old), ("after", new)):
            if key in source:
                out[side][key] = HIDDEN if _is_hidden(key, hide) else source[key]
    return out


# --- the daily check and anchor (run by the scheduler) ------------------------------------------------------------------------------

def anchor_job():
    """Scheduled job: once a day, check the whole chain and write its latest id and hash to the server log (core/audit_verify.py).

    Register it in `CoreModule.scheduled_jobs` as `[audit.anchor_job]`. Returns a short text for `run_jobs` to print."""
    from .audit_verify import run_daily_check

    return run_daily_check()
