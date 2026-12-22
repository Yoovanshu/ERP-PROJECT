"""Checking two-step codes (the six digits from an authenticator app), so that a code works once.

A code belongs to a 30-second step (the "counter"). The step now and one step either side are accepted, which forgives a phone
clock that is a little off. The step of every accepted code is stored on the account (`User.two_step_last_counter`), and a code
from that step or an earlier one is refused. Watching over someone's shoulder, or reading a code from a log, is then no use.

    twostep.verify_code(user, "123456")     sign-in: True once, then False for the same code
    twostep.match_code(secret, "123456")    setup, before the secret belongs to an account: the step it matches, or None
"""
import hmac
import time

import pyotp
from django.db.models import Q

from .models import User

STEP_SECONDS = 30


def _current_step(now=None):
    return int(now if now is not None else time.time()) // STEP_SECONDS


def match_code(secret, code, now=None):
    """The step number `code` belongs to (now, the one before or the one after), or None when it matches none.

    Every candidate is compared, in the same time whatever the answer (hmac.compare_digest). `now` is epoch seconds, for tests.
    """
    code = (code or "").strip()
    totp = pyotp.TOTP(secret)
    matched = None
    for step in range(_current_step(now) - 1, _current_step(now) + 2):
        if hmac.compare_digest(code.encode("utf-8"), totp.generate_otp(step).encode("utf-8")):
            matched = step
    return matched


def verify_code(user, code, now=None):
    """Check a sign-in code for `user`. True and remembered when it is valid and has not been used; otherwise False.

    The stored step only ever goes up, and it is raised with one conditional UPDATE, so two requests that arrive together with
    the same code cannot both succeed. Never raises for a wrong code.
    """
    if not user.two_step_secret:
        return False
    step = match_code(user.two_step_secret, code, now)
    if step is None:
        return False
    newer = Q(two_step_last_counter__isnull=True) | Q(two_step_last_counter__lt=step)
    if User.objects.filter(newer, pk=user.pk).update(two_step_last_counter=step) != 1:
        return False
    user.two_step_last_counter = step
    return True
