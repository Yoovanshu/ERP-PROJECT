"""Who can open which portal, and the decorator every portal page uses.

A person can belong to several portals (a faculty member who is also the Dean
sees Faculty and Office). The portal they last opened is remembered in the
session, so shared pages such as "Book a hall" draw the right sidebar.
"""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied

PORTALS = {
    "student": {"label": "Student", "roles": {"student"}, "home": "portals:student"},
    "faculty": {"label": "Faculty", "roles": {"faculty"}, "home": "portals:faculty"},
    "office": {"label": "Office", "roles": {"office_staff", "dean"}, "home": "portals:office"},
    "admin": {"label": "Admin", "roles": {"super_admin"}, "home": "portals:admin"},
}
# The office portal is for the people who run the department. The super admin is the platform admin: it runs accounts and
# settings in its own portal and never opens the office pages (docs/security/permission-matrix.md).
OFFICE_ROLES = {"office_staff", "dean"}


def is_office(user):
    """True for office staff and the Dean. Not for the super admin (see `is_platform_admin`)."""
    return bool(user and user.is_authenticated and user.has_role(*OFFICE_ROLES))


def is_platform_admin(user):
    """True for the super admin: accounts, roles, modules and the audit log, but no private records. A Django superuser counts."""
    return bool(user and user.is_authenticated and user.has_role("super_admin"))


def needs_two_step(user):
    """True for the accounts that must use two-step sign-in when `REQUIRE_TWO_STEP_FOR_STAFF` is on: office, Dean, super admin and the
    data protection officer (who can anonymise a person, so the account is as sensitive as an office one)."""
    return is_office(user) or is_platform_admin(user) or bool(user and user.is_authenticated and user.has_role("data_protection_officer"))


def portals_for(user):
    """Portal keys this person may open, in display order."""
    if not user or not user.is_authenticated:
        return []
    return [key for key, portal in PORTALS.items() if user.has_role(*portal["roles"])]


def default_portal(user):
    options = portals_for(user)
    for key in ("office", "faculty", "student", "admin"):
        if key in options:
            return key
    return None


def portal_view(portal, roles=None):
    """Decorator for portal pages.

    `portal` is one portal key or a tuple of keys the page is shared by.
    `roles` optionally narrows access further (any one of them is enough).

        @portal_view("office")
        def queue(request): ...

        @portal_view(("student", "faculty"), roles=("office_bearer", "faculty"))
        def book_hall(request): ...

    Sets request.portal, which decides the sidebar and header.
    """
    allowed_portals = (portal,) if isinstance(portal, str) else tuple(portal)

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            user = request.user
            if not user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            mine = [p for p in allowed_portals if user.has_role(*PORTALS[p]["roles"])]
            if not mine:
                raise PermissionDenied("This page belongs to another portal.")
            if roles and not user.has_role(*roles):
                raise PermissionDenied("You do not have the role this page needs.")
            remembered = request.session.get("portal")
            request.portal = remembered if remembered in mine else mine[0]
            return view(request, *args, **kwargs)

        wrapper.portal_keys = allowed_portals
        return wrapper

    return decorator


def require(condition, message="You do not have access to this."):
    """Raise PermissionDenied unless `condition` is true. Keeps checks one line long in views."""
    if not condition:
        raise PermissionDenied(message)
