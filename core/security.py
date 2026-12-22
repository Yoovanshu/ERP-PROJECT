"""Security headers on every page, and the gate in front of the two admin areas.

Two middlewares, both listed in `config/settings/base.py`:

- `SecurityHeadersMiddleware` (right after Django's own `SecurityMiddleware`) makes a fresh nonce for each request
  (`request.csp_nonce`, available to templates as `{{ csp_nonce }}`) and adds the content security policy, the permissions policy
  and the cross-origin resource policy to the response.
- `AdminAreaMiddleware` (after sign-in and two-step, before messages) decides who may open `/django-admin/` and `/cms/`.
"""
import ipaddress
import logging
import secrets
from functools import lru_cache
from urllib.parse import quote

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.shortcuts import redirect
from django.urls import reverse

logger = logging.getLogger("fcb.security")

DJANGO_ADMIN = "django-admin"
CMS = "cms"
ADMIN_AREAS = {"/django-admin": DJANGO_ADMIN, "/cms": CMS}

# Nothing on this site needs the camera, the microphone or any other device. Attendance codes are scanned with the phone's own camera app,
# not inside the page. If a page ever scans inside the browser, change `camera=()` to `camera=(self)` here and say why in the docs.
# The only outside hosts a public page may frame: the privacy-friendly players of YouTube and Vimeo, used by the video slots of the website
# (modules/website). Nothing is loaded from them until a visitor presses play. Anything else a deployment adds goes in `CSP_FRAME_SRC`.
EMBED_HOSTS = ("https://www.youtube-nocookie.com", "https://player.vimeo.com")

PERMISSIONS_POLICY = (
    "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), bluetooth=(), "
    "magnetometer=(), gyroscope=(), accelerometer=()"
)


# Pages shown AT an address that holds a live one-time secret: the welcome link, the email confirmation link and the password reset link. Their answers
# carry `Referrer-Policy: strict-origin`: with the site's usual `same-origin` every style sheet, script and picture such a page loads would send the whole
# address, secret included, as its Referer, and the web server's access log would keep it. With `strict-origin` a browser sends
# only "https://<site>/". NOT `no-referrer`: a browser then submits the page's form with `Origin: null`, which Django's CSRF check refuses, so nobody could
# choose a password (only a real browser shows this: scripts/dev/browser_check.py).
# docker/Caddyfile says the same for its own answers and redacts the Referer header in the log.
TOKEN_PAGES = ("/accounts/welcome/", "/accounts/confirm-email/", "/accounts/password-reset/")


def carries_link_secret(path):
    """True when `path` is one of the pages that are opened from an emailed one-time link (see `TOKEN_PAGES`)."""
    return path.startswith(TOKEN_PAGES)


def admin_area(path):
    """`"django-admin"` or `"cms"` when the path is inside one of the admin areas, otherwise None."""
    for prefix, area in ADMIN_AREAS.items():
        if path == prefix or path.startswith(prefix + "/"):
            return area
    return None


def build_policy(nonce, admin, secure):
    """The Content-Security-Policy value for one response.

    Ordinary pages run only scripts that come from this site or carry this request's nonce. The two admin areas (Wagtail and Django
    admin write inline scripts that cannot carry a nonce) get a looser script rule and may frame their own pages (the page preview).
    Styles allow inline attributes: about 320 places use `style="..."` and that risk is accepted.
    """
    if admin:
        script_src, frame_src, ancestors = "'self' 'unsafe-inline' 'unsafe-eval'", "'self'", "'self'"
    else:
        script_src = f"'self' 'nonce-{nonce}'"
        frame_src = " ".join((*EMBED_HOSTS, *settings.CSP_FRAME_SRC))
        ancestors = "'none'"
    parts = [
        "default-src 'self'",
        f"script-src {script_src}",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "font-src 'self' data:",
        "connect-src 'self'",
        "media-src 'self'",
        f"frame-src {frame_src}",
        "form-action 'self'",
        f"frame-ancestors {ancestors}",
        "base-uri 'self'",
        "object-src 'none'",
    ]
    if secure and not settings.DEBUG:
        parts.append("upgrade-insecure-requests")  # only over HTTPS: the local Mac and Windows apps run on plain HTTP
    return "; ".join(parts)


class SecurityHeadersMiddleware:
    """Nonce, content security policy, permissions policy, cross-origin resource policy, and `Referrer-Policy: strict-origin` on the pages opened from an emailed one-time link."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info.startswith(str(settings.STATIC_URL)):  # style sheets and scripts: nothing to protect, keep them light
            return self.get_response(request)
        if getattr(request, "is_dummy", False):
            # The page editor's preview runs the whole middleware chain a second time on a made-up request for the page's public address.
            # Headers made for that address (a ban on framing) would block the preview frame, so only the real request adds them.
            return self.get_response(request)
        request.csp_nonce = secrets.token_urlsafe(16)
        response = self.get_response(request)
        name = "Content-Security-Policy-Report-Only" if settings.CSP_REPORT_ONLY else "Content-Security-Policy"
        # A view that sets its own policy (for example a private file download) keeps it. A PDF gets none: the policy protects pages,
        # and some browsers' built-in PDF viewers do not work under one.
        pdf = response.get("Content-Type", "").startswith("application/pdf")
        if not pdf and "Content-Security-Policy" not in response and "Content-Security-Policy-Report-Only" not in response:
            response[name] = build_policy(request.csp_nonce, admin_area(request.path_info) is not None, request.is_secure())
        if "Permissions-Policy" not in response:
            response["Permissions-Policy"] = PERMISSIONS_POLICY
        if carries_link_secret(request.path_info):
            response["Referrer-Policy"] = "strict-origin"  # Django's SecurityMiddleware only adds its own policy when none is set
        if response.get("Content-Type", "").startswith("text/html") and "Cross-Origin-Resource-Policy" not in response:
            response["Cross-Origin-Resource-Policy"] = "same-origin"
        return response


@lru_cache(maxsize=8)
def _networks(entries):
    return tuple(ipaddress.ip_network(entry, strict=False) for entry in entries)


def address_allowed(request):
    """True when no allow-list is set, or the visitor's address is inside one of `ADMIN_ALLOWED_NETWORKS`."""
    entries = tuple(settings.ADMIN_ALLOWED_NETWORKS)
    if not entries:
        return True
    from .audit import client_ip

    try:
        address = ipaddress.ip_address(client_ip(request) or "")
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    return any(address in network for network in _networks(entries) if network.version == address.version)


class AdminAreaMiddleware:
    """Who may open `/django-admin/` (the maintainer) and `/cms/` (website editors).

    In this order: the address allow-list and the on/off switch answer "page not found" so a visitor learns nothing; then sign-in;
    then the role; then two-step sign-in when `ADMIN_REQUIRE_TWO_STEP` is on.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        area = admin_area(request.path_info)
        if area is None:
            return self.get_response(request)
        from . import views

        if not address_allowed(request) or (area == DJANGO_ADMIN and not settings.DJANGO_ADMIN_ENABLED):
            return views.error_404(request)
        user = request.user
        if not user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        allowed = user.is_superuser if area == DJANGO_ADMIN else user.has_role("website_editor", "super_admin")
        if not allowed:
            logger.warning("Admin area %s refused for user %s", area, user.pk)
            return views.error_403(request, "This area is only for the people who look after the site.")
        if settings.ADMIN_REQUIRE_TWO_STEP:
            if not user.two_step_enabled:
                return redirect("core:two_step_setup")
            if not request.session.get("two_step_ok"):
                return redirect(f"{reverse('core:two_step_verify')}?next={quote(request.get_full_path())}")
        return self.get_response(request)
