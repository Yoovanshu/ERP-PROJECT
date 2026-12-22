"""Asking a signed-in person to prove it is still them, before something sensitive (adding a passkey).

A person confirms with the password again, or with a current two-step code. Either one opens a 10-minute window, kept in the session
(`reauth_at`, epoch seconds). The same limits as signing in apply: a wrong password counts against the address and the account like
any other (a locked account is refused), and a wrong code counts like a wrong code on the sign-in page, five of which sign the
person out.

    reauth.is_recent(request)                             True inside the 10 minutes
    reauth.confirm(request, user, password="", code="")  "ok", "wrong", "locked" or "signed_out"
"""
import time

from django.contrib.auth import authenticate

from . import signin_guard, twostep

SESSION_KEY = "reauth_at"
WINDOW_SECONDS = 10 * 60


def is_recent(request):
    """True when this session confirmed the person's password or two-step code in the last 10 minutes."""
    at = request.session.get(SESSION_KEY)
    return isinstance(at, int) and 0 <= int(time.time()) - at < WINDOW_SECONDS


def mark(request):
    """Open the 10-minute window now."""
    request.session[SESSION_KEY] = int(time.time())


def confirm(request, user, password="", code=""):
    """Check the signed-in `user`'s password, or (when they have two-step sign-in on) a current six-digit code, and open the window.

    Returns "ok"; "wrong" (the password or code did not match; it was counted); "locked" (the address or account is locked, nothing was
    checked); or "signed_out" (too many wrong codes: the caller must sign the person out, as the code page does).
    The password is never stored or logged. A two-step code that works here is spent, like one used to sign in.
    """
    if signin_guard.blocked_for(request, user.email):
        return "locked"
    if password:
        checked = authenticate(request, username=user.email, password=password)  # counts a failure, and the lock backend applies
        if checked is not None and checked.pk == user.pk:
            mark(request)
            return "ok"
        return "locked" if signin_guard.blocked_for(request, user.email) else "wrong"
    if code and user.two_step_enabled:
        if signin_guard.two_step_locked(user):
            return "signed_out"
        if twostep.verify_code(user, code):
            signin_guard.two_step_passed(user)
            mark(request)
            return "ok"
        return "signed_out" if signin_guard.two_step_failed(request, user) else "wrong"
    return "wrong"
