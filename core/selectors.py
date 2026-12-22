"""Read-only queries for the core pages."""
from .models import AuditEvent

_BROWSERS = (
    ("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("FxiOS", "Firefox"),
    ("Chrome/", "Chrome"), ("CriOS", "Chrome"), ("Safari/", "Safari"),  # Chrome and Edge also say "Safari", so Safari comes last
)
_SYSTEMS = (
    ("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
    ("CrOS", "Chromebook"), ("Macintosh", "Mac"), ("Linux", "Linux"),  # a phone says "like Mac OS X" or "Linux", so phones come first
)


def browser_label(agent):
    """A short description of a stored user agent: "Safari on Mac", "Chrome on Android", or "Unknown browser"."""
    agent = agent or ""
    browser = next((name for needle, name in _BROWSERS if needle in agent), "")
    system = next((name for needle, name in _SYSTEMS if needle in agent), "")
    if browser and system:
        return f"{browser} on {system}"
    return browser or (f"Unknown browser on {system}" if system else "Unknown browser")


def recent_sign_ins(user, limit=10):
    """The person's last `limit` sign-ins, newest first, for the My account page.

    Returns {"rows": [{"at", "ip", "browser"}], "failed": n}. `failed` counts the wrong passwords typed for this account since
    the sign-in before the latest one (all of them, when there is no earlier sign-in): the ones someone else may have tried
    while the person was away.
    """
    logins = list(AuditEvent.objects.filter(actor=user, action="login").order_by("-at")[:limit])
    failures = AuditEvent.objects.filter(actor=user, action="login_failed")
    if len(logins) > 1:
        failures = failures.filter(at__gt=logins[1].at)
    rows = [{"at": event.at, "ip": event.ip, "browser": browser_label((event.changes or {}).get("agent", ""))} for event in logins]
    return {"rows": rows, "failed": failures.count()}
