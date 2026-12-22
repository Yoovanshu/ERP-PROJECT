"""The erasure ledger: a file, kept outside the database and outside the backups, that remembers who was anonymised.

Why it exists. Anonymising a person changes the database. A backup is a copy of the database as it was on one night, so restoring a backup
brings back, with name and contact details, a person who was anonymised after that night. Nothing inside the database can say who, because the
database is exactly what was rolled back. So every anonymising also appends one line to this file, which lives in its own volume (`/data/ledger`),
is not in the backup archive and is not touched by a restore. After a restore, `manage.py reapply_erasures` (which `docker/restore.sh` runs) reads
the file and anonymises again anyone in it who is not anonymised in the database now.

A line is one JSON object and holds no personal data, only what is needed to find the person again:

    {"at":"2026-10-19T09:30:00Z","joined":"2025-07-14T05:12:09Z","reason":"rights_request","user_id":412,"v":1}

`user_id` is the account number, `joined` the moment that account was made (UTC, to the second), `at` the time of the decision (UTC), `reason` a
code (`rights_request` or `officer`; the free-text reason stays in the audit log) and `v` the format version. `joined` is there because account
numbers are not unique over time: a restore rolls the numbering back, so an account made after the restore can get the number of someone
anonymised after the backup. `reapply_erasures` anonymises an account only when both the number and `joined` match, and reports any other
account it finds under that number instead of touching it. The file is only ever appended to. A line that is not exactly this shape makes `reapply_erasures`
refuse to run at all (`LedgerError`, naming the line), because a ledger that cannot be read in full cannot be trusted to be complete; fix or remove
that one line by hand, then run it again.

Where: `settings.ERASURE_LEDGER_PATH`. Empty means no ledger (a laptop, the tests unless they set it). Production sets it (config/settings/prod.py).
The ledger is the only copy of these decisions outside the database, so DUCC keeps it safe: it is in its own Docker volume, and `docker/backup.sh`
keeps a dated copy next to the backups (not inside them) whenever it has changed.
"""
import datetime
import json
import logging
import os
from pathlib import Path

from django.conf import settings
from django.utils import timezone

try:
    import fcntl  # Linux and macOS: lock the file while a line is added, so two web containers never interleave their lines
except ImportError:  # Windows: there is no ledger there in practice (the Windows app has no data protection officer); a single writer is assumed
    fcntl = None

logger = logging.getLogger("fcb.erasure")
VERSION = 1
REASONS = ("rights_request", "officer")
KEYS = {"at", "joined", "reason", "user_id", "v"}


class LedgerError(Exception):
    """A line of the ledger is not in the expected form. The message names the line (counting from 1) and what is wrong with it."""


class LedgerUnavailable(Exception):
    """The ledger file cannot be written. The message is written for the person who sees it."""


def ledger_path():
    """The ledger file as a Path, or None when no ledger is configured."""
    value = getattr(settings, "ERASURE_LEDGER_PATH", None)
    return Path(value) if value else None


def check_writable():
    """Make sure a line can be added, before anything is changed: make the folder if needed and open the file for appending.
    Does nothing when no ledger is configured. Raises LedgerUnavailable."""
    path = ledger_path()
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8"):
            pass
    except OSError as error:
        raise LedgerUnavailable(
            f"The erasure ledger cannot be written ({error.strerror or type(error).__name__}), so nothing was anonymised. "
            "Ask the server team to fix the ledger folder, then try again."
        ) from error


def _stamp(moment):
    return moment.astimezone(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def record(user_id, joined, reason, at=None):
    """Append one line to the ledger and make sure it reaches the disk. `joined` is the account's `date_joined`. Returns the line written (without
    its line break), or None when no ledger is configured. Raises OSError when the file cannot be written."""
    path = ledger_path()
    if path is None:
        return None
    line = json.dumps({"at": _stamp(at or timezone.now()), "joined": _stamp(joined), "reason": reason, "user_id": int(user_id), "v": VERSION},
                      separators=(",", ":"), sort_keys=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        if fcntl is not None:
            fcntl.flock(handle, fcntl.LOCK_EX)
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return line


def record_after_commit(user_id, joined, reason):
    """The ledger line for an anonymising that has just been committed. A failure here cannot undo the erasure, so it is logged loudly
    and written to the audit log, where the data protection officer and the server team will see it. Never raises."""
    try:
        record(user_id, joined, reason)
    except Exception:  # noqa: BLE001 - the erasure is done; the failure must be seen, not raised into a finished request
        logger.critical("The erasure of user #%s was NOT written to the erasure ledger. Add the line by hand or run reapply_erasures --record-existing.", user_id)
        from . import audit

        audit.log("update", summary=f"Erasure ledger could not be written for user #{user_id}. A restore would bring this person back until it is recorded.")


def _check_line(number, text):
    """The parsed entry of one ledger line, or LedgerError."""
    try:
        entry = json.loads(text)
    except ValueError as error:
        raise LedgerError(f"Line {number} is not valid JSON ({error.__class__.__name__}).") from error
    if not isinstance(entry, dict) or set(entry) != KEYS:
        raise LedgerError(f"Line {number} must be an object with exactly these keys: {', '.join(sorted(KEYS))}.")
    if entry["v"] != VERSION:
        raise LedgerError(f"Line {number} has format version {entry['v']!r}; this program reads version {VERSION}.")
    if type(entry["user_id"]) is not int or entry["user_id"] < 1:
        raise LedgerError(f"Line {number}: user_id must be a whole number above zero.")
    if entry["reason"] not in REASONS:
        raise LedgerError(f"Line {number}: reason must be one of {', '.join(REASONS)}.")
    for key in ("at", "joined"):
        try:
            datetime.datetime.strptime(str(entry[key]), "%Y-%m-%dT%H:%M:%SZ")
        except ValueError as error:
            raise LedgerError(f"Line {number}: {key} must be a UTC time such as 2026-10-19T09:30:00Z.") from error
    return entry


def entries(path=None):
    """Every entry of the ledger, oldest first, as a list of dicts. Raises LedgerError, naming the line, at the first line that is not in the
    expected form (a blank line is skipped). An empty or missing file gives an empty list."""
    path = Path(path) if path else ledger_path()
    if path is None or not path.exists():
        return []
    found = []
    with open(path, encoding="utf-8") as handle:
        for number, text in enumerate(handle, start=1):
            if text.strip():
                found.append(_check_line(number, text))
    return found


def recorded_ids(path=None):
    """The account numbers that are in the ledger."""
    return {entry["user_id"] for entry in entries(path)}


def reapply(dry_run=False, path=None):
    """Anonymise again everyone in the ledger who is not anonymised in the database now (a system action: no officer is asked, because the
    decision was already made). Returns a dict: `lines`, `people`, `reapplied` (account numbers), `already` (how many were fine), `missing`
    (account numbers this database does not have, for example one made after the backup), `other_person` (account numbers that now belong to a
    different account, one made on another day: left alone, because the number was reused after a restore; a number the ledger holds for two
    people, one line for each day the account was made, is matched to the account it names, so an earlier person's line never hides a later one), `blocked` ([(account number, reason)] for someone who
    cannot be anonymised now, such as the last active super admin) and `dry_run`.

    The whole ledger is read first: if any line is malformed (LedgerError) nothing is changed. Each person is anonymised in its own transaction,
    audited like any anonymising ("Re-applied from the erasure ledger"), and no new ledger line is written. Safe to run twice."""
    from . import personal_data
    from .models import User

    found = entries(path)
    people = {}  # account number -> {the day the account was made: its first ledger line}: after a restore one number can be two people
    for entry in found:
        people.setdefault(entry["user_id"], {}).setdefault(entry["joined"], entry)
    users = User.objects.in_bulk(list(people))
    result = {"lines": len(found), "people": sum(len(by_day) for by_day in people.values()), "reapplied": [], "already": 0, "missing": [],
              "other_person": [], "blocked": [], "dry_run": dry_run}
    for user_id, by_day in people.items():
        user = users.get(user_id)
        if user is None:
            result["missing"].append(user_id)
            continue
        entry = by_day.get(_stamp(user.date_joined))  # the line about THIS account, not the first line that carries the number
        if entry is None:
            result["other_person"].append(user_id)
        elif personal_data.is_anonymised(user):
            result["already"] += 1
        elif dry_run:
            result["reapplied"].append(user_id)
        else:
            try:
                personal_data.anonymise_person(user, f"Re-applied from the erasure ledger (decided {entry['at'][:10]}, {entry['reason']})", None,
                                               system=True, ledger=False)
                result["reapplied"].append(user_id)
            except ValueError as problem:
                result["blocked"].append((user_id, str(problem)))
    return result


def record_existing(path=None):
    """Add a ledger line for every account that is anonymised in the database but not in the ledger (people anonymised before the ledger existed).
    The time is the day of the audit entry that anonymised them, or now when there is none. Returns how many lines were added."""
    from .models import AuditEvent, User
    from .personal_data import STAND_IN_DOMAIN

    known = recorded_ids(path)
    added = 0
    for user in User.objects.filter(email__endswith="@" + STAND_IN_DOMAIN).order_by("pk"):
        if user.pk in known:
            continue
        event = AuditEvent.objects.filter(action="anonymise", object_id=str(user.pk)).order_by("id").first()
        record(user.pk, user.date_joined, "officer", at=event.at if event else None)
        added += 1
    return added
