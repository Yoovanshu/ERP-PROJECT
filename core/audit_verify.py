"""Checking the audit log's hash chain, and the daily anchors that let the check catch a rewritten chain.

    verify_chain()                 walk every event in id order, recompute each hash, find the first broken link
    check_anchors(lines)           compare saved anchor lines with the events they name
    run_daily_check()              the scheduled job: verify, write one FCB-AUDIT-ANCHOR line, remember the result

What each check can and cannot see:
- A row whose fields were changed: its recomputed hash differs from the stored one.
- A row removed from the middle: the next row's `prev_hash` is not the hash of the row now before it.
- A whole tail removed, or every later row recomputed after an edit: the chain alone cannot see this. The anchors can, because
  each one is a line in the server's journal (outside the database) that names an event id and its hash.
"""
import datetime
import logging
import re
from collections import namedtuple

from django.core.cache import cache
from django.utils import timezone

from .audit_hash import event_hash, fields_of
from .models import AuditEvent

security_log = logging.getLogger("fcb.security")

ANCHOR_PREFIX = "FCB-AUDIT-ANCHOR"
ANCHOR_PATTERN = re.compile(r"FCB-AUDIT-ANCHOR id=(?P<id>\d+) hash=(?P<hash>[0-9a-f]{64}) at=(?P<at>\S+)")
STATUS_KEY = "fcb:audit:chain-status"  # the last check, kept in the cache for the Audit log page
STATUS_SECONDS = 4 * 24 * 3600
CHUNK = 2000

Problem = namedtuple("Problem", "id kind expected found")
ChainResult = namedtuple("ChainResult", "ok count last_id last_hash problem")


def anchor_line(event, at=None):
    """The one line written to the server log: `FCB-AUDIT-ANCHOR id=<last id> hash=<last hash> at=<ISO time, UTC>`."""
    at = at or timezone.now()
    return f"{ANCHOR_PREFIX} id={event.id} hash={event.hash} at={at.astimezone(datetime.timezone.utc).isoformat()}"


def verify_chain(since_id=None):
    """Recompute the chain in id order. With `since_id`, start at the first event whose id is at least that, and trust the one before it.

    Returns ChainResult(ok, count, last_id, last_hash, problem). `count` is the number of events checked. On the first broken link
    `ok` is False and `problem` is Problem(id, kind, expected, found): kind "hash" means the row does not match its own hash (it was
    changed), kind "link" means its prev_hash is not the hash of the row before it (a row between them was removed or changed)."""
    previous = None  # the stored hash of the event before the one being looked at
    start = since_id or 0
    if since_id:
        previous = AuditEvent.objects.filter(id__lt=since_id).order_by("-id").values_list("hash", flat=True).first()
    last_id, last_hash, count = None, "", 0
    cursor = start - 1 if start else 0
    while True:
        batch = list(AuditEvent.objects.filter(id__gt=cursor).order_by("id")[:CHUNK])
        if not batch:
            break
        for event in batch:
            expected_prev = previous if previous is not None else ""
            if event.prev_hash != expected_prev:
                return ChainResult(False, count, last_id, last_hash, Problem(event.id, "link", expected_prev, event.prev_hash))
            expected = event_hash(fields_of(event), event.prev_hash)
            if event.hash != expected:
                return ChainResult(False, count, last_id, last_hash, Problem(event.id, "hash", expected, event.hash))
            previous, last_id, last_hash, count = event.hash, event.id, event.hash, count + 1
        cursor = batch[-1].id
    return ChainResult(True, count, last_id, last_hash, None)


def describe(problem):
    """A plain sentence for a broken link."""
    if problem.kind == "link" and not problem.expected:
        return f"Broken link at event {problem.id}: it is the first row in the log but names an earlier row ({problem.found}). Rows at the start were removed."
    if problem.kind == "link":
        return (f"Broken link at event {problem.id}: it should follow a row with hash {problem.expected} "
                f"but names {problem.found or '(none)'}. A row before it was changed or removed.")
    return f"Event {problem.id} does not match its own hash: expected {problem.expected}, found {problem.found}. The row was changed."


def parse_anchors(lines):
    """The (id, hash, at) of every anchor line in `lines` (any text: other journal lines and prefixes are ignored)."""
    found = []
    for line in lines:
        match = ANCHOR_PATTERN.search(line)
        if match:
            found.append((int(match["id"]), match["hash"], match["at"]))
    return found


def check_anchors(lines):
    """Compare saved anchor lines with the log. Returns a list of plain sentences, one per anchor that no longer matches (empty = all good).

    An anchor fails when the event it names is gone (removed) or carries a different hash (rewritten)."""
    problems = []
    for event_id, saved_hash, at in parse_anchors(lines):
        current = AuditEvent.objects.filter(id=event_id).values_list("hash", flat=True).first()
        if current is None:
            problems.append(f"Anchor of {at}: event {event_id} is missing from the log. It was removed.")
        elif current != saved_hash:
            problems.append(f"Anchor of {at}: event {event_id} has hash {current} but the saved line says {saved_hash}. The chain was rewritten.")
    return problems


# --- the scheduled job ------------------------------------------------------------------------------------------------------------

def _store_status(result, when):
    state = {"ok": result.ok, "at": when.isoformat(), "events": result.count, "last_id": result.last_id,
             "problem": describe(result.problem) if result.problem else ""}
    cache.set(STATUS_KEY, state, STATUS_SECONDS)
    return state


def last_status():
    """The result of the most recent daily check as a dict {ok, at, events, last_id, problem}, or None if it has never run.

    Read from the cache; if the cache was emptied (a restart of Redis, say) the latest `audit_check` event in the log is used.
    Never runs a verification, so it is safe to call on every page view."""
    state = cache.get(STATUS_KEY)
    if state:
        return state
    event = AuditEvent.objects.filter(action="audit_check").order_by("-id").first()
    if event is None:
        return None
    info = event.changes or {}
    return {"ok": bool(info.get("ok")), "at": event.at.isoformat(), "events": info.get("events", 0), "last_id": info.get("last_id"),
            "problem": info.get("problem", "")}


def _against_previous(result):
    """Compare today's chain with what the last daily check recorded and return a plain sentence for every disagreement.

    Catches what the chain alone cannot: rows cut from the END of the log, a log that shrank, and a log that was rebuilt (the event the
    last check ended on is gone, or has another hash). The previous result is the latest `audit_check` event, or the cached status when
    the log has been emptied. It cannot catch a log emptied together with every `audit_check` event and the cache: that is what the anchor
    lines in the server journal are for."""
    problems = []
    event = AuditEvent.objects.filter(action="audit_check").order_by("-id").first()
    previous = (event.changes or {}) if event is not None else (cache.get(STATUS_KEY) or {})
    last_id = previous.get("last_id")
    if not last_id:
        return problems
    if result.count < previous.get("events", 0):
        problems.append(f"The log holds {result.count} events; the last check counted {previous.get('events')}. Events were removed.")
    if result.last_id is None or result.last_id < last_id:
        problems.append(f"The newest event is {result.last_id}; the last check ended on {last_id}. The end of the log was cut.")
    saved_hash = previous.get("last_hash")
    if saved_hash:
        current = AuditEvent.objects.filter(id=last_id).values_list("hash", flat=True).first()
        if current != saved_hash:
            problems.append(f"Event {last_id}, where the last check ended, is missing or has another hash. The log was rebuilt.")
    return problems


def run_daily_check(now=None):
    """Verify the whole chain, write one anchor line to the `fcb.security` logger and record the result. At most once a day.

    The anchor line lands in the server's journal, which is kept outside the database for 200 days, so a chain that is later
    rewritten no longer matches the anchors saved from it. A broken chain is also written at ERROR level as FCB-AUDIT-ALERT.
    The result goes into the cache (for the Audit log page) and into the log itself as an `audit_check` event, which is also how the
    job knows it already ran today. Returns a short text for `run_jobs`."""
    from . import audit

    now = now or timezone.now()
    today = timezone.localtime(now).date()
    day_start = timezone.make_aware(datetime.datetime.combine(today, datetime.time.min))
    if AuditEvent.objects.filter(action="audit_check", at__gte=day_start).exists():
        return "already checked today"
    if not AuditEvent.objects.exists():
        if (cache.get(STATUS_KEY) or {}).get("last_id"):  # an earlier check saw events and now there are none
            security_log.error("FCB-AUDIT-ALERT the audit log is empty, but an earlier check saw events. It was emptied.")
            return "AUDIT LOG EMPTIED"
        return "nothing to check yet"  # a brand-new install: check (and anchor) once there is a first event
    result = verify_chain()
    cut = _against_previous(result)
    for sentence in cut:
        security_log.error("FCB-AUDIT-ALERT %s", sentence)
    last = AuditEvent.objects.order_by("-id").first()
    if last is not None:
        security_log.warning(anchor_line(last, now))  # WARNING so the line passes the logger's level in every setting
    if result.ok and cut:
        summary = f"Audit log checked: chain intact but {len(cut)} sign(s) that events were removed or rebuilt"
    elif result.ok:
        summary = f"Audit log checked: chain intact, {result.count} events"
    else:
        summary = f"Audit log checked: CHAIN BROKEN at event {result.problem.id}"
        security_log.error("FCB-AUDIT-ALERT chain broken: %s", describe(result.problem))
    state = _store_status(result, now)
    if cut:  # the Audit log page must not say "intact" when the end of the log was cut
        state.update(ok=False, problem=" ".join(cut))
        cache.set(STATUS_KEY, state, STATUS_SECONDS)
    audit.log("audit_check", summary=summary, changes={"ok": result.ok and not cut, "events": result.count, "last_id": result.last_id,
                                                         "last_hash": result.last_hash, "problem": state["problem"] or " ".join(cut)})
    return summary
