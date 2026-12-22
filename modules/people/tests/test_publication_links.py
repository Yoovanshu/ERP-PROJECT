"""A publication link on a teacher's public page is a web address, never `javascript:` or `data:`.

The teacher types the link on My profile; it is shown to every visitor of the public page. The form refuses anything but http and https, and the page
leaves out a stored link that is not one, so a record saved before the check cannot put a script address on the page either.
"""
import pytest
from django.urls import reverse

from modules.people.forms import MyProfileForm
from modules.people.models import Faculty
from modules.people.rules import web_link

pytestmark = pytest.mark.django_db


def form_for(person, publications):
    return MyProfileForm({"bio": "Research", "orcid": "", "publications_text": publications, "areas_text": ""}, instance=person)


@pytest.mark.parametrize("link", ["javascript:alert(document.cookie)", "JavaScript:alert(1)", "data:text/html,<script>alert(1)</script>", "vbscript:x", "file:///etc/passwd",
                                  "//attacker.example/x", "doi.org/10.1000/xyz", "ftp://files.example/paper.pdf", "https://", "http://exa mple.com"])
def test_the_form_refuses_a_publication_link_that_is_not_a_web_address(faculty, link):
    editor = form_for(faculty, f"A paper | Journal | 2024 | {link}")
    assert not editor.is_valid()
    assert "Line 1" in editor.errors["publications_text"][0] and "http://" in editor.errors["publications_text"][0]


def test_the_error_names_the_line_that_has_the_bad_link(faculty):
    editor = form_for(faculty, "Good | J | 2023 | https://doi.org/10.1000/xyz\nBad | J | 2024 | javascript:alert(1)")
    assert not editor.is_valid() and editor.errors["publications_text"][0].startswith("Line 2")


def test_web_links_blank_links_and_lines_without_a_link_are_saved_as_before(faculty):
    text = "One | Journal A | 2023 | https://doi.org/10.1000/xyz\nTwo | Journal B | 2024 | http://example.org/paper.pdf\nThree | Journal C | 2022\nFour"
    editor = form_for(faculty, text)
    assert editor.is_valid(), editor.errors
    editor.save()
    faculty.refresh_from_db()
    assert [p["url"] for p in faculty.publications] == ["https://doi.org/10.1000/xyz", "http://example.org/paper.pdf", "", ""]
    assert [p["title"] for p in faculty.publications] == ["One", "Two", "Three", "Four"]


def test_my_profile_shows_the_refusal_and_stores_nothing(faculty, client):
    client.force_login(faculty.user)
    page = client.post(reverse("people:my_profile"), {"bio": "x", "orcid": "", "areas_text": "", "publications_text": "Paper | J | 2024 | javascript:alert(1)"})
    assert page.status_code == 200 and "must be a web address" in page.content.decode()
    faculty.refresh_from_db()
    assert faculty.publications == []


@pytest.mark.parametrize("stored", ["javascript:alert(1)", "data:text/html,x", " JaVaScRiPt:alert(1)", "\tjavascript:alert(1)", "vbscript:x", "/relative/path", "//host/x"])
def test_the_public_page_leaves_out_a_stored_link_that_is_not_a_web_address(faculty, client, stored):
    """Saved before the check existed, or written through the admin: the title stays, the link goes."""
    faculty.is_public = True
    faculty.publications = [{"title": "A study of fees", "venue": "J. Commerce", "year": "2024", "url": stored}]
    faculty.save()
    page = client.get(faculty.get_absolute_url()).content.decode()
    assert "A study of fees" in page and "alert(1)" not in page and 'href="javascript' not in page.lower() and 'href="data:' not in page.lower()
    assert 'href="/relative/path"' not in page and 'href="//host/x"' not in page


def test_the_public_page_still_links_a_web_address(faculty, client):
    faculty.is_public = True
    faculty.publications = [{"title": "A study of fees", "venue": "J. Commerce", "year": "2024", "url": "https://doi.org/10.1000/xyz"}]
    faculty.save()
    assert 'href="https://doi.org/10.1000/xyz"' in client.get(faculty.get_absolute_url()).content.decode()


@pytest.mark.parametrize("url, expected", [("https://doi.org/10.1/x", "https://doi.org/10.1/x"), (" http://a.example/b ", "http://a.example/b"), ("javascript:alert(1)", ""),
                                           ("ftp://a.example/x", ""), ("", ""), (None, ""), ("https:///nohost", ""), ("mailto:a@b.example", "")])
def test_web_link_keeps_only_http_and_https_addresses_with_a_host(url, expected):
    assert web_link(url) == expected


def test_publications_that_are_not_records_do_not_break_the_page(faculty, client):
    faculty.is_public = True
    faculty.publications = ["just text", {"title": "Real one", "venue": "", "year": "", "url": ""}]
    faculty.save()
    page = client.get(faculty.get_absolute_url())
    assert page.status_code == 200 and "Real one" in page.content.decode()
    assert Faculty.objects.get(pk=faculty.pk).public_publications == [{"title": "Real one", "venue": "", "year": "", "url": ""}]
