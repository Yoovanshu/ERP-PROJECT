"""Portal home pages and quick-find. Everything shown comes from module widgets."""
from django.shortcuts import redirect, render
from django.utils import timezone

from core.modules import SearchResult, registry
from core.permissions import PORTALS, default_portal, portal_view

LEADS = {
    "student": "Your classes, requests and notices in one place.",
    "faculty": "Your classes, rosters and approvals for today.",
    "office": "Queues, halls and alerts across the department.",
    "admin": "Accounts, roles, modules and the audit log. Private records stay closed to this portal.",
}


def greeting(now=None):
    hour = (now or timezone.localtime()).hour
    if 5 <= hour < 12:
        return "Good morning"
    if 12 <= hour < 17:
        return "Good afternoon"
    return "Good evening"


def home(request):
    """/portal/ sends each person to the portal they use most."""
    if not request.user.is_authenticated:
        return redirect(f"/accounts/login/?next={request.path}")
    portal = request.session.get("portal") or default_portal(request.user)
    if portal not in PORTALS or not request.user.has_role(*PORTALS[portal]["roles"]):
        portal = default_portal(request.user)
    if portal is None:
        return render(request, "portals/no_portal.html", status=403)
    return redirect(PORTALS[portal]["home"])


def _dashboard(request, portal):
    request.session["portal"] = portal
    request.portal = portal
    widgets = registry.widgets_for(request, portal)
    return render(request, "portals/dashboard.html", {
        "widgets": widgets,
        "greeting": greeting(),
        "lead": LEADS[portal],
        "today": timezone.localdate(),
    })


@portal_view("student")
def student(request):
    return _dashboard(request, "student")


@portal_view("faculty")
def faculty(request):
    return _dashboard(request, "faculty")


@portal_view("office")
def office(request):
    return _dashboard(request, "office")


@portal_view("admin")
def admin(request):
    """The platform admin's home: cards for people and roles, modules, approval chains, the audit log and the website editor."""
    return _dashboard(request, "admin")


def find(request):
    """Quick-find results (HTMX). Pages from the menu first, then records from modules."""
    if not request.user.is_authenticated:
        return render(request, "portals/partials/finder_results.html", {"hits": [], "q": ""})
    q = request.GET.get("q", "").strip()
    hits = []
    if len(q) >= 2:
        portal = request.session.get("portal") or default_portal(request.user)
        for _, items in registry.nav_for(request.user, portal) if portal else []:
            for item in items:
                if q.lower() in item.label.lower():
                    hits.append(SearchResult(item.label, item.url(), "Page", "", ""))
        for module in registry.enabled():
            try:
                hits.extend(module.portal_search(q, request)[:6])
            except Exception:  # noqa: BLE001 - one module's search failing must not break the finder
                continue
    return render(request, "portals/partials/finder_results.html", {"hits": hits[:24], "q": q})
