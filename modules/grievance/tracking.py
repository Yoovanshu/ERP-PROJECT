"""The grievance a visitor has open on this device, kept in the session for a short while.

A person without an account follows a grievance with its ticket number and access code. So the page does not ask for the code at every click, the
ticket is remembered in the session, but only while the device is being used: after `IDLE_MINUTES` without a request the key is refused and
cleared. A shared computer (a library, a lab) therefore forgets the ticket soon, and the session row never ties an account to an anonymous
grievance for long. A signed-in person who raises an anonymous grievance gets nothing stored at all (`views.new` shows the receipt in the reply).

    remember(request, item, receipt=None)   keep the ticket (and, once, the receipt with the access code) for this device
    tracked(request)                        (ticket id or None, expired?) and counts as use: the idle time starts again
    receipt_of(request)                     the receipt kept by `remember`, or None once it is old
    forget(request)                         clear all of it
"""
from django.utils import timezone

TRACK_KEY = "grievance_track"  # the ticket this visitor has opened with its code
TRACK_AT = "grievance_track_at"  # when this device last used it (seconds since 1970)
RECEIPT_KEY = "grievance_receipt"  # {"id", "ticket", "code", "at"}: the receipt page, shown once
IDLE_MINUTES = 15


def _now():
    return timezone.now().timestamp()


def _fresh(at):
    """True when `at` is a recent time. A missing or odd value (a session from before this rule) is stale."""
    return isinstance(at, (int, float)) and 0 <= _now() - at <= IDLE_MINUTES * 60


def remember(request, item, receipt=None):
    """Keep `item` open on this device for `IDLE_MINUTES` of no use. `receipt` is {"ticket", "code"} for the page shown right after sending."""
    request.session[TRACK_KEY] = str(item.pk)
    request.session[TRACK_AT] = _now()
    if receipt is not None:
        request.session[RECEIPT_KEY] = {"id": str(item.pk), "ticket": receipt["ticket"], "code": receipt["code"], "at": _now()}


def tracked(request):
    """(the ticket id open on this device or None, True when it was just closed for lack of use). Using it keeps it open."""
    key = request.session.get(TRACK_KEY)
    if not key:
        return None, False
    if not _fresh(request.session.get(TRACK_AT)):
        forget(request)
        return None, True
    request.session[TRACK_AT] = _now()
    return key, False


def receipt_of(request):
    """The receipt kept after sending, or None when there is none or it is old (then it is cleared, with the code in it)."""
    receipt = request.session.get(RECEIPT_KEY)
    if not receipt:
        return None
    if not _fresh(receipt.get("at")):
        request.session.pop(RECEIPT_KEY, None)
        return None
    return receipt


def forget(request):
    """Close the ticket on this device: the key, its time and any receipt."""
    for key in (TRACK_KEY, TRACK_AT, RECEIPT_KEY):
        request.session.pop(key, None)
