"""The public information pages every official website is expected to have: accessibility statement, sitemap, terms of use, copyright and linking.

They are plain Django pages. The tests prove they open for a visitor, take their contact and their times from the settings (nothing written into
the template), that the two legal pages say they are drafts and the others do not, that the footer links to all four, and that the sitemap keeps
step with the menu.
"""
import re
from pathlib import Path

import pytest

from modules.website.context_processors import PUBLIC_NAV
from modules.website.models import SiteSettings

PAGES = [("/accessibility/", "Accessibility statement"), ("/sitemap/", "Sitemap"), ("/terms/", "Terms of use"), ("/copyright/", "Copyright and linking")]


@pytest.mark.parametrize("path,heading", PAGES)
def test_a_visitor_can_open_each_page(client, db, path, heading):
    response = client.get(path)
    html = response.content.decode()
    assert response.status_code == 200
    assert f"<h1>{heading}</h1>" in html and html.count("<main") == 1 and 'lang="en-IN"' in html
    assert "<title>" + heading in html


@pytest.mark.parametrize("path,heading", PAGES)
def test_the_footer_of_every_public_page_links_to_all_four(client, db, path, heading):
    html = client.get(path).content.decode()
    footer = html[html.index('<footer class="site-foot">'):]
    for target, _ in PAGES:
        assert f'href="{target}"' in footer


def test_the_footer_link_is_named_accessibility(client, db):
    assert ">Accessibility</a>" in client.get("/security/").content.decode()


def test_the_contact_comes_from_site_settings_and_follows_a_change(client, db):
    SiteSettings.objects.create(website_email="web.team@example.org", office_email="front.desk@example.org")
    html = client.get("/accessibility/").content.decode()
    assert 'href="mailto:web.team@example.org"' in html and 'href="mailto:front.desk@example.org"' in html
    assert "website@commerce.example" not in html
    SiteSettings.objects.update(website_email="later@example.org")
    assert 'href="mailto:later@example.org"' in client.get("/accessibility/").content.decode()


def test_the_statement_names_the_real_sign_out_times(client, db, settings):
    settings.SESSION_IDLE_MINUTES_STAFF = 17
    settings.SESSION_IDLE_MINUTES = 95
    settings.SESSION_WARNING_SECONDS = 180
    html = client.get("/accessibility/").content.decode()
    assert "after 17 minutes without activity" in html and "after 95 minutes" in html and "3 minutes before you are signed out" in html


def test_the_statement_says_what_was_checked_when_and_what_is_missing(client, db):
    html = client.get("/accessibility/").content.decode()
    assert "Thursday, 29 October 2026" in html  # the date of ACCESSIBILITY_CHECK: change both when the checks are run again
    from modules.website.views_info import ACCESSIBILITY_CHECK

    assert f"looked at {ACCESSIBILITY_CHECK['pages']} pages" in html and f"{ACCESSIBILITY_CHECK['runs']} checks in all" in html
    assert f"on {ACCESSIBILITY_CHECK['keyboard_pages']} kinds of page" in html
    assert "WCAG" in html and "GIGW" in html and "not been audited" in html
    for gap in ("no pages in Hindi", "screen readers", "PDF letters"):
        assert gap in html
    assert "Tell us about a problem" in html and "/grievance/" in html


def test_the_statement_does_not_claim_conformance(client, db):
    html = client.get("/accessibility/").content.decode().lower()
    assert "fully accessible" not in html and "fully compliant" not in html and "we meet wcag" not in html


@pytest.mark.parametrize("path", ["/terms/", "/copyright/"])
def test_the_legal_pages_say_they_are_drafts_for_the_legal_office(client, db, path):
    html = client.get(path).content.decode()
    assert "Draft. To confirm with the legal office." in html and "To be decided by the legal office" in html
    assert "Draft last changed on Friday, 23 October 2026" in html


@pytest.mark.parametrize("path", ["/accessibility/", "/sitemap/"])
def test_the_other_pages_are_not_marked_as_legal_drafts(client, db, path):
    assert "To confirm with the legal office" not in client.get(path).content.decode()


def test_the_sitemap_lists_every_page_of_the_menu(client, db):
    html = client.get("/sitemap/").content.decode()
    for _, url in PUBLIC_NAV:
        assert f'href="{url}"' in html, url


def test_the_sitemap_lists_the_four_pages_and_the_programmes(client, db, structure):
    html = client.get("/sitemap/").content.decode()
    for target, _ in PAGES + [("/privacy/", ""), ("/security/", ""), ("/grievance/", ""), ("/accounts/login/", "")]:
        assert f'href="{target}"' in html
    assert re.search(r'href="/programmes/[^"]+/"', html)


def test_no_address_is_written_into_the_templates():
    folder = Path(__file__).resolve().parents[1] / "templates" / "website" / "info"
    for template in folder.glob("*.html"):
        assert "@commerce.du.ac.in" not in template.read_text(encoding="utf-8"), template.name  # the address is a Site settings value
