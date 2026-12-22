"""Shows the current privacy notice once to a signed-in person who has not acknowledged it (a page with "I have read this").

It runs for portal pages (`/portal/`) and the website editor (`/cms/`), for a normal page load only: not for a form being sent, not for a partial page
that HTMX asks for, and not for the notice page itself. The version already acknowledged is remembered in the session, so the database is asked once
per sign-in. With no notice published nothing is asked. This is an acknowledgement that the person saw the notice, not consent for the core processing.
"""
from urllib.parse import quote

from django.shortcuts import redirect
from django.urls import reverse

from core.modules import registry

from . import services

SESSION_KEY = "privacy_notice_seen"
WATCHED = ("/portal/", "/cms/")
EXEMPT = ("/portal/privacy/notice/",)


class NoticeMiddleware:
    """Sends a person who has not acknowledged the current privacy notice to the page that shows it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if (request.method == "GET" and user is not None and user.is_authenticated and request.path.startswith(WATCHED)
                and not request.path.startswith(EXEMPT) and not request.headers.get("HX-Request")
                and registry.is_enabled("privacy")):  # its pages are closed while the module is off, so there is nowhere to send people
            notice = services.current_notice()
            if notice is not None and request.session.get(SESSION_KEY) != notice.version:
                if services.has_acknowledged(user, notice):
                    request.session[SESSION_KEY] = notice.version
                else:
                    return redirect(f"{reverse('privacy:acknowledge')}?next={quote(request.get_full_path())}")
        return self.get_response(request)
