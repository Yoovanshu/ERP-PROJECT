"""A module that is switched off in Settings, Modules closes its pages: every address that belongs to it answers 404.

Switching a module off used to hide its menus, cards, search hits and jobs only; anyone who knew the address still reached the pages. The
runbook tells the super admin to switch a module off when one of its pages is being
abused or shows the wrong person's data, so the page itself must go. Nothing is deleted: the data stays, and switching the module back
on opens the pages again.

An address belongs to a module when its URL namespace is the module's key (`fees:mine` belongs to `fees`). Never closed:
- `core` (sign-in, Settings, the Modules page itself, files), `academics`, `people` and `website` (the public site): the rest of the site stands on them;
- `portals`, the admin areas and Wagtail: they are not modules;
- the check of an issued letter, `/verify/` (`services:verify`, `services:verify_token`): a letter already handed out carries a QR code that
  must keep working for the people it was shown to, even while the Service Desk is off;
- the public privacy notice (`privacy:notice`): the notice people were promised stays readable.

The switches are read once per request (`core.modules.registry`, cached 30 seconds and forgotten when a switch changes).
"""
from django.http import Http404
from django.urls import Resolver404, resolve

from .modules import registry

ALWAYS_ON = frozenset({"core", "academics", "people", "website", "portals"})
STAYS_OPEN = frozenset({"services:verify", "services:verify_token", "privacy:notice"})


def closed_module(path):
    """The key of the switched-off module that owns this address, or None when the address is open (or belongs to no module)."""
    try:
        match = resolve(path)
    except Resolver404:
        return None
    app = match.app_names[0] if match.app_names else ""
    if not app or app in ALWAYS_ON or registry.get(app) is None:
        return None
    if match.view_name in STAYS_OPEN or registry.is_enabled(app):
        return None
    return app


class ModuleSwitchMiddleware:
    """Answers 404 for a page of a module that is switched off."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if closed_module(request.path_info):
            raise Http404("This part of the site is switched off.")
        return self.get_response(request)
