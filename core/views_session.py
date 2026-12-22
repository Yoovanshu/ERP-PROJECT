"""The one endpoint behind the "You will be signed out soon" dialog: `POST /accounts/session/extend/` ("Stay signed in")."""
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from . import session_clock, throttle

EXTEND_LIMIT = 20  # presses in ten minutes from one address: far more than a person needs, far fewer than a script would use


@require_POST
@never_cache
def extend_session(request):
    """Restart the silence timer of the signed-in person who pressed the button. Answers JSON for ui/static/ui/js/session-warning.js.

    What: sets the session's `last_seen` to now, nothing else, so the sign-in time and the fixed total time are untouched (the middleware has
    already refused a session that is past either limit before this runs, so an ended session cannot be revived here).
    Who: any signed-in person, for their own session only. Method: POST only (anything else is 405) and protected by the CSRF token.
    Answers: 200 with the seconds left; 401 when nobody is signed in; 429 when the button was pressed too often. Not audited: it changes no record.
    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "signed_out"}, status=401)
    if throttle.too_many(request, "session_extend", limit=EXTEND_LIMIT, seconds=600):
        return JsonResponse({"error": "too_many"}, status=429)
    clock = session_clock.extend_idle(request)
    if clock is None:
        return JsonResponse({"error": "signed_out"}, status=401)
    return JsonResponse(clock)
