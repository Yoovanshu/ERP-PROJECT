"""The one place an audit event is hashed.

Every event stores `prev_hash` (the hash of the event before it) and its own `hash`. The hash covers the previous hash and every
field of the event except its database id, so changing a row, or removing one from the middle, breaks the chain from that point on
and `manage.py verify_audit_log` names the first broken link.

This module has no Django imports on purpose: it is used when an event is written (`core.audit.seal`), when the chain is checked
(`core.audit_verify`) and by migration 0004, which fills the two columns for events written before they existed. Do not change
`event_hash` once events exist: it would make every old event look tampered with.

    fields = fields_of(event)               # the id-less fields, as a dict
    event_hash(fields, event.prev_hash)     # 64 hex characters
"""
import datetime
import hashlib
import ipaddress
import json

# The fields that are hashed, in the order they are written down (the JSON itself is sorted by key).
FIELDS = ("at", "actor_id", "action", "object_type", "object_id", "summary", "changes", "ip")
GENESIS = ""  # the prev_hash of the very first event


def fields_of(event):
    """The hashed fields of an event (a model row, or anything with the same attributes) as a plain dict. The id is not included."""
    return {name: getattr(event, name) for name in FIELDS}


def _utc_text(value):
    """A moment as ISO text in UTC. A naive datetime is taken to be UTC already; text is passed through unchanged."""
    if isinstance(value, datetime.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=datetime.timezone.utc)
        return value.astimezone(datetime.timezone.utc).isoformat()
    return value


def _address_text(value):
    """An IP address in one fixed written form, so the text an address had when written and the text the database gives back agree."""
    if not value:
        return None
    try:
        return ipaddress.ip_address(str(value).strip()).exploded
    except ValueError:
        return str(value)


def canonical_json(fields, prev_hash):
    """The exact text that is hashed: sorted keys, no spaces, UTF-8 characters kept, anything unusual written as text."""
    body = {name: fields.get(name) for name in FIELDS}
    body["at"] = _utc_text(body["at"])
    body["ip"] = _address_text(body["ip"])
    body["changes"] = body["changes"] if body["changes"] is not None else {}
    body["prev_hash"] = prev_hash or GENESIS
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def event_hash(fields, prev_hash):
    """SHA-256 (64 lowercase hex characters) of the canonical JSON of the event's fields and the previous event's hash."""
    return hashlib.sha256(canonical_json(fields, prev_hash).encode("utf-8")).hexdigest()
