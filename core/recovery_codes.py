"""Recovery codes: ten single-use codes that let a person past the two-step page when the phone is lost.

    codes = recovery_codes.make_codes(user, by=user)    ten new codes, shown to the person ONCE; the older set is retired
    recovery_codes.remaining(user)                      how many unused codes are left
    recovery_codes.accept(user, "abcd-efgh")            sign-in: the number left after this one, or None when it is not valid
    recovery_codes.retire_all(user, by=actor)           two-step turned off or reset: every code stops working

How the codes are kept. A code is eight characters from 31 (letters and digits without lookalikes: no i, l, o, 0 or 1), written
`abcd-efgh`: 31**8 = 852 billion codes, about 39.6 bits, so it can be typed from paper. Only a hash is stored: PBKDF2-SHA256 with a random
salt for each code (Django's hasher, made by `hash_code`) and checked by `matches`. A fast hash such as plain SHA-256 or a keyed HMAC
could be guessed offline in hours by someone who held a copy of the database, because 39.6 bits is small; a slow salted hash makes each guess
cost real time, and the sign-in limit (`two_step` in `FCB_RATE_LIMITS`) stops guessing on the site.

How slow. The codes are made by the computer, not chosen by a person, so every one of the 852 billion is as likely as any other; no
dictionary or habit helps a guesser, and the hash only has to make a plain count of tries expensive. A code set is hashed with `ITERATIONS`
(250,000) rounds, not Django's 1,000,000 for passwords: ten of them took 3.0 seconds with 1,000,000 (a person waiting after "Turn on
two-step", and a wrong code at the code page), and take about 0.7 seconds with 250,000 on the same computer. Finding one given code from a stolen copy of the table still takes 426 billion tries on average, each of 250,000 rounds:
over 100 days on one top graphics card, and the thief would still need the account's password, because a code only stands in for the six-digit
code. `MIN_ITERATIONS` (200,000) is the floor: a test fails below it. Hashes made earlier keep their own count (Django writes the count into
the stored hash and `matches` reads it from there), so every old code still works and is never rehashed. A code set is replaced as a
whole, so the old 1,000,000-round codes disappear as people make new sets.
A code is `used_at` when it signs someone in and `retired_at` when it is replaced; rows are never deleted.
"""
import re
import secrets

from django.conf import settings
from django.contrib.auth.hashers import PBKDF2PasswordHasher, get_hasher, identify_hasher, make_password
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from . import audit
from .models import RecoveryCode
from .notify import notify
from .outbox import queue_email
from .templatetags.core_tags import clock, fulldate

ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # 31 symbols, none that look like another
LENGTH = 8
COUNT = 10
LOW = 2  # at this many left or fewer the person is told to make new codes
ITERATIONS = 250_000  # PBKDF2-SHA256 rounds for a new code; Django's own count for passwords is 1,000,000 (see the top of this file for why this is enough)
MIN_ITERATIONS = 200_000  # never go below this: core/tests/test_recovery_codes.py fails if ITERATIONS does
_IGNORED = re.compile(r"[\s\-]+")


def new_code():
    """One fresh code in the written form `abcd-efgh`, from the system's secure random source."""
    raw = "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))
    return f"{raw[:4]}-{raw[4:]}"


def hash_code(cleaned):
    """The stored form of one code (already `normalise`d): a salted hash made by the site's first password hasher.

    With the usual hasher, PBKDF2-SHA256, the hash uses `ITERATIONS` rounds (or fewer only when the site's own hasher is set lower, so a test
    or a small machine is never made slower than its passwords). With any other first hasher it is that hasher's normal hash.
    The stored string names its algorithm and its rounds, so `matches` verifies it, and every hash made earlier, whatever count it has.
    """
    hasher = get_hasher("default")
    if isinstance(hasher, PBKDF2PasswordHasher):
        return hasher.encode(cleaned, hasher.salt(), iterations=min(ITERATIONS, hasher.iterations))
    return make_password(cleaned)


def matches(cleaned, stored):
    """True when `cleaned` (a `normalise`d code) is the code behind the stored hash `stored`. Never raises for a hash it cannot read: that is False.

    The check runs at the cost written in the stored hash, so a hash made with 1,000,000 rounds (the sets made before `ITERATIONS` existed)
    is checked with 1,000,000 and a new one with `ITERATIONS`. It does not use `check_password`, because that pads every wrong answer up to the
    cost of a password (Django's `harden_runtime`, a defence against telling accounts apart by timing, which cannot matter here: the ten
    hashes tried all belong to the person who is signing in) and a wrong code would again cost ten times 1,000,000 rounds.
    """
    try:
        return identify_hasher(stored).verify(cleaned, stored)
    except (ValueError, TypeError):  # an unknown or empty hash (identify_hasher raises ValueError; None raises TypeError)
        return False


def normalise(typed):
    """The code as it is hashed: lower case, with spaces and hyphens taken out, so "ABCD efgh" and "abcd-efgh" are the same code."""
    return _IGNORED.sub("", (typed or "").lower())


def active(user):
    """The person's codes that can still be used: not used and not retired."""
    return RecoveryCode.objects.filter(user=user, used_at__isnull=True, retired_at__isnull=True)


def remaining(user):
    """How many unused, unretired codes the person has."""
    return active(user).count()


@transaction.atomic
def make_codes(user, by=None):
    """Make a new set of ten codes for `user` and retire the set they had. Returns the ten codes in plain text.

    Inputs: the person, and `by`, who asked (the person, after typing their password or a code again). The plain codes exist only in
    the returned list: the caller shows them once and keeps them nowhere; the database holds only salted hashes (`hash_code`, `ITERATIONS` rounds,
    ten of them in about 0.7 seconds rather than 3). Writes an audit
    entry with how many codes were left before and after (never a code). Raises nothing, publishes no event.
    """
    codes = []
    while len(codes) < COUNT:
        code = new_code()
        if code not in codes:
            codes.append(code)
    hashes = [hash_code(normalise(code)) for code in codes]  # the slow part (about 0.7 s): done before the first write, so no row stays locked while it runs
    left = active(user).count()
    active(user).update(retired_at=timezone.now())
    RecoveryCode.objects.bulk_create([RecoveryCode(user=user, code_hash=code_hash) for code_hash in hashes])
    audit.log("update", user, summary=f"New recovery codes made ({COUNT}); {left} older ones retired", actor=by or user,
              changes=audit.diff({"recovery_codes_left": left}, {"recovery_codes_left": COUNT, "recovery_codes_made": COUNT}))
    return codes


def retire_all(user, by=None):
    """Retire every unused code of `user` (two-step sign-in was turned off or reset). Returns how many were retired.

    Writes an audit entry only when there was something to retire. Rows stay, with `retired_at` set.
    """
    retired = active(user).update(retired_at=timezone.now())
    if retired:
        audit.log("update", user, summary=f"Recovery codes retired ({retired})", actor=by,
                  changes=audit.diff({"recovery_codes_left": retired}, {"recovery_codes_left": 0}))
    return retired


def use(user, typed):
    """Spend one recovery code. True when `typed` matches an unused code of `user` (which is then marked used), else False.

    The code is marked used with one conditional UPDATE, so two requests that arrive together with the same code cannot both
    succeed. Never raises for a wrong code. Writes nothing: `accept` adds the audit entry, the email and the count.
    """
    cleaned = normalise(typed)
    if len(cleaned) != LENGTH or not set(cleaned) <= set(ALPHABET):
        return False
    for row in active(user):
        if matches(cleaned, row.code_hash):
            claimed = RecoveryCode.objects.filter(pk=row.pk, used_at__isnull=True, retired_at__isnull=True).update(used_at=timezone.now())
            return claimed == 1
    return False


def accept(user, typed):
    """Check a recovery code typed instead of a two-step code. Returns the number of codes left after it, or None when it is not valid.

    A valid code is used up, an audit entry is written (the code itself is not), a notice goes to the person's portal and an email to
    their address ("A recovery code was used to sign in ... If this was not you, contact the department office."). The caller signs
    the person in, shows the number left (and a warning at `LOW` or fewer) and counts a None against the two-step limit
    (`core.signin_guard.two_step_failed`).
    """
    if not use(user, typed):
        return None
    left = remaining(user)
    when = timezone.now()
    audit.log("update", user, summary=f"Recovery code used to sign in ({left} left)", actor=user,
              changes=audit.diff({"recovery_codes_left": left + 1}, {"recovery_codes_left": left}))
    stamp = f"{fulldate(when)} at {clock(when)}"
    notify([user], "A recovery code was used on your account", f"A recovery code was used to sign in to your account on {stamp}. {left} left.",
           link=reverse("core:account"), kind="security")
    queue_email(
        user.email,
        "A recovery code was used on your FCB Digital Campus account",
        (
            f"Hello {user.get_short_name()},\n\n"
            f"A recovery code was used to sign in to your account on {stamp}. "
            "If this was not you, contact the department office.\n"
            f"Office email: {settings.FCB['OFFICE_EMAIL']}\n"
        ),
        user=user,
    )
    return left
