"""Values every template can use: platform settings, the portal menu and the unread count."""
from django.conf import settings
from django.utils import timezone

from . import session_clock
from .modules import registry
from .permissions import PORTALS, portals_for


def _nav(request, portal):
    """Sidebar sections as plain dicts, with the best-matching item marked active."""
    sections = []
    best, best_len = None, -1
    for title, items in registry.nav_for(request.user, portal):
        rows = []
        for item in items:
            url = item.url()
            badge = None
            if item.badge:
                try:
                    badge = item.badge(request.user) or None
                except Exception:  # a broken counter must never break the page
                    badge = None
            row = {"label": item.label, "url": url, "icon": item.icon, "badge": badge, "active": False}
            if url != "#" and request.path.startswith(url) and len(url) > best_len:
                best, best_len = row, len(url)
            rows.append(row)
        sections.append({"title": title, "items": rows})
    if best is not None:
        best["active"] = True
    return sections


def csp(request):
    """`{{ csp_nonce }}` for inline scripts: `<script nonce="{{ csp_nonce }}">`. Made per request by core.security."""
    return {"csp_nonce": getattr(request, "csp_nonce", "")}


def _shell(request, user, portal):
    """The signed-in parts of the page frame: the portals the person may switch to, the unread count and the sidebar with its counters.

    Worked out once per request and remembered on it: a page that draws a card, a partial or a form from inside its own template renders more
    than one template with this request, and each would otherwise run the sidebar's counters again. The key is the person, the portal and the
    address, so it is never reused for anything else."""
    key = (user.pk, portal, request.path)
    kept = request.__dict__.get("_fcb_shell")
    if kept is not None and kept[0] == key:
        return kept[1]
    extras = {
        "my_portals": [{"key": name, "label": PORTALS[name]["label"], "home": PORTALS[name]["home"]} for name in portals_for(user)],
        "unread_count": user.notifications.filter(read_at__isnull=True).count(),
    }
    if portal:
        extras["portal_label"] = PORTALS[portal]["label"]
        extras["portal_nav"] = _nav(request, portal)
    request._fcb_shell = (key, extras)
    return extras


def platform(request):
    ctx = {
        "FCB": settings.FCB,
        "SITE_URL": settings.SITE_URL,
        "DEMO_MODE": settings.FCB.get("DEMO_MODE", False),
        "now": timezone.localtime(),
        # Who to ask about personal data (DATA_PROTECTION_CONTACT), shown on the privacy notice, My data and the footer.
        "data_protection_contact": (settings.DATA_PROTECTION_CONTACT or "").strip() or "The department will name its data protection contact before launch.",
        "data_protection_contact_named": bool((settings.DATA_PROTECTION_CONTACT or "").strip()),
    }
    user = getattr(request, "user", None)
    portal = getattr(request, "portal", None)
    ctx["current_portal"] = portal
    if user is not None and user.is_authenticated:
        ctx.update(_shell(request, user, portal))
        ctx["session_clock"] = session_clock.remaining(request)  # the seconds left before sign-out, for the warning dialog (None: no clock yet)
    return ctx
