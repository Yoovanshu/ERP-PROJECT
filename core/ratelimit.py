"""Rate limits and lockouts, counted in Django's cache.

Two layers. The first knows nothing about policies and only counts:

    ratelimit.hit(key, seconds)       add one to a counter that lives for `seconds` after its first use; returns the new total
    ratelimit.count(key)              the current total (0 when there is none)
    ratelimit.block(key, seconds)     refuse `key` for `seconds` (this also zeroes its counter)
    ratelimit.is_blocked(key)         seconds left on a block, 0 when there is none
    ratelimit.reset(key)              forget the counter and the block

Counting is atomic (`cache.add` then `cache.incr`), so two requests at the same moment never lose a count.

The second layer reads a named policy from `settings.FCB_RATE_LIMITS` and builds the key from a name and an identifier
(an address, or the hash of an email):

    ratelimit.fail("login_account", ratelimit.email_key(email))   count a failure; locks once the limit is reached
    ratelimit.attempt("two_step", ident)                          count an attempt BEFORE it is checked; False when it must be refused
    ratelimit.failed_attempt("two_step", ident)                   the counted attempt was wrong; locks once the count is at the limit
    ratelimit.refund("login_ip", ident)                           the counted attempt was right; take it back (counters of failures only)
    ratelimit.locked_for("login_account", ident)                  seconds still locked, 0 when open
    ratelimit.used("reset_ip", ip)                                count one use; True once it goes past the limit
    ratelimit.clear("login_account", ident)                       unlock and start counting again

An email is never part of a key as typed: `email_key` hashes the lower-cased address, so the cache holds nothing readable.
"""
import hashlib
import math
import time
from dataclasses import dataclass

from django.conf import settings
from django.core.cache import cache


@dataclass(frozen=True)
class Policy:
    """One named limit: `limit` events inside `seconds`; a failure policy then locks for `lock_seconds`."""

    limit: int
    seconds: int
    lock_seconds: int


# --- counting ---------------------------------------------------------------------------------

def hit(key, seconds):
    """Add one to the counter `key` and return the new total. The counter expires `seconds` after its first use."""
    for _ in range(2):
        cache.add(key, 0, seconds)  # does nothing when the counter already exists
        try:
            return cache.incr(key)
        except ValueError:  # it expired between add and incr; make it again
            continue
    cache.set(key, 1, seconds)
    return 1


def count(key):
    """The current total of the counter `key`, 0 when it does not exist."""
    return cache.get(key, 0)


def block(key, seconds):
    """Refuse `key` for `seconds`. The counter is zeroed, so the person starts clean when the block ends.

    The block is written first and the counter removed after it, so an attempt that counts itself in between sees the block when it looks again."""
    cache.set(f"{key}:blocked", int(time.time()) + seconds, seconds)
    cache.delete(key)


def is_blocked(key):
    """Whole seconds left on the block of `key`, rounded up. 0 means it is not blocked."""
    until = cache.get(f"{key}:blocked")
    if not until:
        return 0
    return max(0, math.ceil(until - time.time()))


def reset(key):
    """Forget the counter and the block of `key`."""
    cache.delete_many([key, f"{key}:blocked"])


# --- named policies -----------------------------------------------------------------------------

def email_key(email):
    """A stable, unreadable stand-in for an email: the first 32 hex digits of the SHA-256 of the lower-cased address."""
    return hashlib.sha256((email or "").strip().lower().encode("utf-8")).hexdigest()[:32]


def policy(name):
    """The policy `name` from settings.FCB_RATE_LIMITS. A policy without lock_seconds locks for its own window."""
    entry = settings.FCB_RATE_LIMITS[name]
    return Policy(limit=int(entry["limit"]), seconds=int(entry["seconds"]), lock_seconds=int(entry.get("lock_seconds", entry["seconds"])))


def _key(name, ident):
    return f"rl:{name}:{ident}"


def fail(name, ident):
    """Count one failure under policy `name`. Returns True when `ident` is locked after this failure (or already was)."""
    rule, key = policy(name), _key(name, ident)
    if is_blocked(key):
        return True
    if hit(key, rule.seconds) >= rule.limit:
        block(key, rule.lock_seconds)
        return True
    return False


def attempt(name, ident):
    """Count one attempt under policy `name` BEFORE it is checked. True when it may go ahead (check the password or the code), False when it must be refused.

    Counting after the check let a burst of parallel requests all pass the lock check, all be checked, and only then be counted: a thousand guesses
    for one lock. Here the count is one atomic step (`cache.incr`) that comes first, so every parallel attempt gets its own number and the ones past
    the limit are refused without being checked. The caller then reports the answer: `failed_attempt` when it was wrong (this is what locks), or
    `clear` (or `refund`) when it was right.

    The block is looked at before the count and again after it, because the attempt that reaches the limit sets the block and clears the counter
    while another is between its look and its count."""
    rule, key = policy(name), _key(name, ident)
    if is_blocked(key):
        return False
    total = hit(key, rule.seconds)
    if is_blocked(key):
        return False
    return total <= rule.limit


def count_attempt(name, ident):
    """Count one attempt under policy `name` BEFORE it is checked, without ever refusing it. For a counter that another rule judges: the sign-in
    limit of an account also counts wrong two-step codes, but a lock made by wrong passwords must not stop the person who has already typed the
    right password from entering their code. Returns the new total."""
    return hit(_key(name, ident), policy(name).seconds)


def failed_attempt(name, ident):
    """The attempt counted by `attempt` was wrong. Locks `ident` when the count has reached the limit. Returns True when it is locked (now or already)."""
    rule, key = policy(name), _key(name, ident)
    if is_blocked(key):
        return True
    if count(key) >= rule.limit:
        block(key, rule.lock_seconds)
        return True
    return False


def refund(name, ident):
    """The attempt counted by `attempt` was right: take its count back, so a counter that is meant to hold failures only (an address shared by a
    whole campus) is not used up by people who sign in correctly. Never goes below zero."""
    key = _key(name, ident)
    if count(key) > 0:
        try:
            cache.decr(key)
        except ValueError:  # it expired a moment ago
            pass


def locked_for(name, ident):
    """Seconds `ident` is still locked under policy `name`, 0 when it is open."""
    return is_blocked(_key(name, ident))


def used(name, ident):
    """Count one use under policy `name`. True once the uses in the window go past the limit (the next one is refused)."""
    rule = policy(name)
    return hit(_key(name, ident), rule.seconds) > rule.limit


def clear(name, ident):
    """Lift the lock and the count of `ident` under policy `name`."""
    reset(_key(name, ident))
