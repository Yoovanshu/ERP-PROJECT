"""How long a signed-in person has left before the server signs them out, so a page can warn them first (WCAG 2.2.1, Timing Adjustable).

The numbers come from the same session values and the same settings as `core.middleware.SessionTimeoutMiddleware`, which stays the only
authority: this module only reads, and the warning on the page is advice. `extend_idle` is the one thing that writes, and it writes only the idle
clock (`last_seen`), never the sign-in time, so nothing can run past the fixed total time (SESSION_ABSOLUTE_HOURS).
"""
import time

from django.conf import settings


def idle_minutes_for(user):
    """The silence limit for this person, by the middleware's own rule (office staff, Dean, super admin, website editor get the short one)."""
    from .middleware import SessionTimeoutMiddleware

    if settings.SESSION_IDLE_MINUTES == settings.SESSION_IDLE_MINUTES_STAFF:
        return settings.SESSION_IDLE_MINUTES  # one limit for everybody: no need to look up roles
    return settings.SESSION_IDLE_MINUTES_STAFF if SessionTimeoutMiddleware._is_staff(user) else settings.SESSION_IDLE_MINUTES


def remaining(request, now=None):
    """Seconds left, as a dict, or None when the session has no clock yet.

    `idle_left`: until the silence limit; `absolute_left`: until the fixed total time; `left`: the smaller of the two; `ends_by`: which one that is
    ("idle" or "absolute"); `signed_in_at`: the sign-in time (it names this sign-in, so several tabs can tell they share one); `warn_seconds`:
    how long before the end the page warns. Nothing is below zero."""
    session = getattr(request, "session", None)
    if session is None:
        return None
    signed_in_at, last_seen = session.get("signed_in_at"), session.get("last_seen")
    if signed_in_at is None or last_seen is None:
        return None
    now = int(time.time() if now is None else now)
    idle_left = max(0, idle_minutes_for(request.user) * 60 - (now - last_seen))
    absolute_left = max(0, settings.SESSION_ABSOLUTE_HOURS * 3600 - (now - signed_in_at))
    return {
        "idle_left": idle_left, "absolute_left": absolute_left, "left": min(idle_left, absolute_left),
        "ends_by": "idle" if idle_left <= absolute_left else "absolute",
        "signed_in_at": signed_in_at, "warn_seconds": settings.SESSION_WARNING_SECONDS, "absolute_hours": settings.SESSION_ABSOLUTE_HOURS,
    }


def extend_idle(request, now=None):
    """Restart the silence clock because the person pressed "Stay signed in". Writes `last_seen` only. Returns the new `remaining(...)`."""
    now = int(time.time() if now is None else now)
    request.session["last_seen"] = now
    return remaining(request, now)
