"""Security headers: the content security policy and its nonce, the two policies, frame, permissions and resource policies.

Also two guard rails that keep every template inside the policy: no inline event handlers, no inline script without a nonce, and
no Alpine expression that the CSP build of Alpine cannot run (the browser check `scripts/dev/csp_check.py` is the real proof;
these tests catch a regression before anyone opens a browser).
"""
import re
from pathlib import Path

import pytest
from django.http import HttpResponse
from django.test import RequestFactory

from core.security import SecurityHeadersMiddleware, build_policy

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = [path for folder in ("core", "ui", "portals", "modules") for path in (ROOT / folder).rglob("*.html") if "/pdf/" not in path.as_posix()]


def policy_of(response):
    return dict(part.strip().split(" ", 1) if " " in part.strip() else (part.strip(), "") for part in response["Content-Security-Policy"].split(";"))


def test_an_ordinary_page_carries_a_policy_whose_nonce_matches_the_one_in_the_page(client, db):
    response = client.get("/security/")
    page_nonces = set(re.findall(r'<script nonce="([^"]+)"', response.content.decode()))
    header_nonce = re.search(r"'nonce-([^']+)'", response["Content-Security-Policy"]).group(1)
    assert page_nonces == {header_nonce}


def test_every_request_gets_a_fresh_nonce(client, db):
    first = re.search(r"'nonce-([^']+)'", client.get("/security/")["Content-Security-Policy"]).group(1)
    second = re.search(r"'nonce-([^']+)'", client.get("/security/")["Content-Security-Policy"]).group(1)
    assert first != second and len(first) >= 20


def test_the_ordinary_policy_allows_only_this_site_and_the_two_video_players_as_frames(client, db):
    rules = policy_of(client.get("/security/"))
    assert rules["default-src"] == "'self'"
    assert "'unsafe-inline'" not in rules["script-src"] and "'unsafe-eval'" not in rules["script-src"]
    assert rules["frame-src"] == "https://www.youtube-nocookie.com https://player.vimeo.com"  # only the privacy-friendly video players, loaded after a click
    assert rules["frame-ancestors"] == "'none'"
    assert rules["object-src"] == "'none'" and rules["base-uri"] == "'self'" and rules["form-action"] == "'self'"
    assert rules["style-src"] == "'self' 'unsafe-inline'"  # the known, accepted risk: about 320 style attributes


def test_the_editor_and_the_django_admin_get_the_looser_policy(client, db):
    for path in ("/cms/", "/django-admin/"):
        rules = policy_of(client.get(path))  # a redirect to the sign-in page still carries the header
        assert "'unsafe-inline'" in rules["script-src"] and "'unsafe-eval'" in rules["script-src"]
        assert "nonce-" not in rules["script-src"]  # a nonce would make the browser ignore 'unsafe-inline'
        assert rules["frame-ancestors"] == "'self'" and rules["frame-src"] == "'self'"


def test_no_other_frame_is_allowed_by_default_and_extra_hosts_come_from_the_setting(client, db, settings):
    assert settings.CSP_FRAME_SRC == []
    settings.CSP_FRAME_SRC = ["https://www.google.com"]
    assert policy_of(client.get("/security/"))["frame-src"] == "https://www.youtube-nocookie.com https://player.vimeo.com https://www.google.com"


def test_report_only_sends_the_other_header_and_blocks_nothing(client, db, settings):
    settings.CSP_REPORT_ONLY = True
    response = client.get("/security/")
    assert "Content-Security-Policy" not in response
    assert response["Content-Security-Policy-Report-Only"].startswith("default-src 'self'")


def test_pages_cannot_be_framed_and_scripts_get_no_device_access(client, db):
    response = client.get("/security/")
    assert response["X-Frame-Options"] == "DENY"
    for feature in ("camera=()", "microphone=()", "geolocation=()", "payment=()", "usb=()"):
        assert feature in response["Permissions-Policy"]


def test_html_pages_are_same_origin_only_but_static_files_carry_no_extra_headers(client, db):
    assert client.get("/security/")["Cross-Origin-Resource-Policy"] == "same-origin"
    static = client.get("/static/ui/css/base.css")
    assert "Cross-Origin-Resource-Policy" not in static and "Content-Security-Policy" not in static


def test_a_view_that_sets_its_own_policy_keeps_it():
    middleware = SecurityHeadersMiddleware(lambda request: HttpResponse("file", headers={"Content-Security-Policy": "sandbox"}))
    assert middleware(RequestFactory().get("/files/x/"))["Content-Security-Policy"] == "sandbox"


def test_the_made_up_request_of_the_page_editors_preview_gets_no_headers_of_its_own():
    """Wagtail runs the whole middleware chain again for a preview, on a request for the page's public address. Headers made for that
    address (frame-ancestors 'none') would stop the editor from showing the preview in its own frame."""
    middleware = SecurityHeadersMiddleware(lambda request: HttpResponse("preview"))
    dummy = RequestFactory().get("/fcb-home/")
    dummy.is_dummy = True
    response = middleware(dummy)
    assert "Content-Security-Policy" not in response and "Permissions-Policy" not in response and not hasattr(dummy, "csp_nonce")


def test_a_pdf_carries_no_page_policy_but_an_image_does():
    pdf = SecurityHeadersMiddleware(lambda request: HttpResponse(b"%PDF", content_type="application/pdf"))(RequestFactory().get("/files/x/"))
    svg = SecurityHeadersMiddleware(lambda request: HttpResponse(b"<svg/>", content_type="image/svg+xml"))(RequestFactory().get("/files/y/"))
    assert "Content-Security-Policy" not in pdf and "Permissions-Policy" in pdf
    assert svg["Content-Security-Policy"].startswith("default-src 'self'")  # an uploaded SVG cannot run inline script
    assert "Cross-Origin-Resource-Policy" not in svg  # that header is for web pages only


def test_upgrade_insecure_requests_only_over_https_and_never_in_debug(settings):
    settings.DEBUG = False
    assert "upgrade-insecure-requests" in build_policy("n", admin=False, secure=True)
    assert "upgrade-insecure-requests" not in build_policy("n", admin=False, secure=False)  # the Mac and Windows apps use plain HTTP
    settings.DEBUG = True
    assert "upgrade-insecure-requests" not in build_policy("n", admin=False, secure=True)


# --- guard rails over the templates ---------------------------------------------------------------------

def test_no_template_has_an_inline_event_handler_or_a_javascript_link():
    handler = re.compile(r"""\son[a-z]+\s*=\s*["']""")
    problems = [f"{path.relative_to(ROOT)}" for path in TEMPLATES if handler.search(path.read_text(encoding="utf-8")) or "javascript:" in path.read_text(encoding="utf-8")]
    assert not problems, f"Inline handlers are blocked by the content security policy; use data-autosubmit, data-print, data-close-dialog or an Alpine @click: {problems}"


def test_every_inline_script_carries_the_nonce():
    inline = re.compile(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/(?:ld\+)?json\")[^>]*>")
    problems = []
    for path in TEMPLATES:
        for tag in inline.findall(path.read_text(encoding="utf-8")):
            if 'nonce="{{ csp_nonce }}"' not in tag:
                problems.append(f"{path.relative_to(ROOT)}: {tag}")
    assert not problems, f"An inline script without a nonce is blocked by the browser: {problems}"


@pytest.mark.parametrize("pattern,why", [
    (r"=>", "arrow functions"), (r"`", "template strings"), (r";", "several statements"), (r"\b(?:window|document|navigator)\b", "browser globals"),
    (r"\b(?:setTimeout|JSON|Math|Date)\b", "browser globals"), (r"\bnew [A-Z]", "new"), (r"\bif \(", "if statements"),
])
def test_alpine_attributes_stay_inside_what_the_csp_build_can_run(pattern, why):
    attribute = re.compile(r"""(?:\sx-[a-z:.-]+|\s@[a-z.:-]+|\s:[a-z-]+)="([^"]*)\"""")
    problems = []
    for path in TEMPLATES:
        for value in attribute.findall(path.read_text(encoding="utf-8")):
            if re.search(pattern, value):
                problems.append(f"{path.relative_to(ROOT)}: {value[:80]}")
    assert not problems, f"The Alpine CSP build cannot run {why} in an attribute; make a component in ui/static/ui/js/components.js: {problems}"
