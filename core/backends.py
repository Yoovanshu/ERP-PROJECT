"""The lockout check that sits in front of the password check (settings.AUTHENTICATION_BACKENDS)."""
from django.core.exceptions import PermissionDenied

from . import signin_guard


class LockoutBackend:
    """Refuses to look at a password while the visitor's address or the typed email is locked.

    Django asks each backend in turn. Raising PermissionDenied here stops the search, so a locked account is refused even with
    the right password, whatever asked: the sign-in page, or any other code that calls `authenticate()`. The website editor and the
    Django admin have no sign-in form of their own, they send people to the site's page. When nothing is locked this backend does
    nothing and the normal password check runs. It has no `get_user`, on purpose: it never owns a session.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        if signin_guard.blocked_for(request, username or kwargs.get("email")):
            raise PermissionDenied("Too many sign-in attempts.")
        return None
