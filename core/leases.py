"""A lease: the right to run something that must run in one place at a time, kept as a row in the database.

The scheduled jobs (`manage.py run_jobs`) must not run twice at once, however many `jobs` containers are started. A PostgreSQL advisory lock
would do it, but a session-level lock is lost or leaked behind PgBouncer's transaction pooling (the next transaction may use another server
connection), so the lock is a row instead (`JobLease`): one row per name, with the holder and the time it runs out. It works the same on
SQLite and PostgreSQL, goes through PgBouncer like every other query, and frees itself when the holder dies, because an expired lease can be
taken by anyone.

    if leases.acquire("scheduled-jobs", holder, seconds=900):     # take it, or renew it if it is already ours
        ...                                                        # do the work
        leases.hold_until("scheduled-jobs", holder, next_due)      # keep others away until the next round is due

`acquire` is one atomic UPDATE (or one INSERT for the very first time), so two processes asking at the same moment cannot both win.
"""
import datetime
import os
import socket

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .models import JobLease

JOBS = "scheduled-jobs"  # the lease the scheduled jobs loop takes


def holder_id():
    """A name for this process: the container's host name and the process number. Different for every container and every run."""
    return f"{socket.gethostname()}:{os.getpid()}"[:120]


def acquire(name, holder, seconds, now=None):
    """Take the lease `name` for `holder` for `seconds`. True when it is now ours: nobody held it, the holder's time had run out, or we already held it.
    False when someone else holds it and their time has not run out."""
    now = now or timezone.now()
    until = now + datetime.timedelta(seconds=seconds)
    taken = JobLease.objects.filter(name=name).filter(Q(holder=holder) | Q(expires_at__lte=now)).update(holder=holder, expires_at=until, updated_at=now)
    if taken:
        return True
    try:
        with transaction.atomic():
            JobLease.objects.create(name=name, holder=holder, expires_at=until)
        return True
    except IntegrityError:  # the row exists and someone else's time has not run out (or another process made it a moment ago)
        return False


def hold_until(name, holder, until):
    """Move the end of our own lease to `until`, earlier or later. Does nothing when the lease is no longer ours. Returns True when it moved."""
    return bool(JobLease.objects.filter(name=name, holder=holder).update(expires_at=until, updated_at=timezone.now()))


def release(name, holder, now=None):
    """Give the lease back at once: anyone may take it from now on. Does nothing when it is not ours."""
    return hold_until(name, holder, now or timezone.now())


def holder_of(name, now=None):
    """Who holds the lease now (the holder's name), or None when nobody does."""
    now = now or timezone.now()
    row = JobLease.objects.filter(name=name, expires_at__gt=now).first()
    return row.holder if row else None
