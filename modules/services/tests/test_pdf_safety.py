"""The PDF engine is locked down: it reads no file outside its folders and reaches no web address, a real letter and ID card
sheet still render with their fonts, and the office preview sits in a frame that cannot run script."""
import logging
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse

from core import approvals, pdf
from core.pdf import RefusedUrl, check_url, render_pdf, safe_url_fetcher
from modules.services import services
from modules.services.models import DocumentTemplate, IssuedDocument

from .samples import FONT


@pytest.fixture
def fetched(monkeypatch):
    """The addresses the PDF engine asked for, in order."""
    urls, real = [], pdf.safe_url_fetcher

    def spy(url, *args, **kwargs):
        urls.append(url)
        return real(url, *args, **kwargs)

    spy._fail_on_errors = False
    monkeypatch.setattr(pdf, "safe_url_fetcher", spy)
    return urls


# --- what the PDF engine may load ----------------------------------------------------------------------------------------

REFUSED_URLS = [
    "file:///etc/passwd", "FILE:///etc/passwd", "file:///proc/self/environ", Path(settings.BASE_DIR, "manage.py").as_uri(),
    Path(settings.BASE_DIR, "db.sqlite3").as_uri(), Path(settings.BASE_DIR, "ui", "static", "ui", "css", "base.css").as_uri(),
    "file://example.com/etc/passwd", FONT.parent.as_uri() + "/../../../../manage.py", FONT.parent.as_uri() + "/..%2f..%2f..%2f..%2fmanage.py",
    "../../../../manage.py", "/etc/passwd", "http://example.com/x.png", "https://example.com/x.png", "http://169.254.169.254/",
    "http://169.254.169.254/latest/meta-data/iam/security-credentials/", "http://localhost:8000/portal/", "ftp://example.com/x", "gopher://example.com/",
    "jar:file:///etc/passwd!/x", "file:///etc/passwd\x00.woff2", "",
]


@pytest.mark.parametrize("url", REFUSED_URLS)
def test_the_pdf_engine_refuses_files_outside_its_folders_and_every_web_address(url, caplog):
    with caplog.at_level(logging.WARNING, logger="fcb.security"):
        with pytest.raises(RefusedUrl):
            safe_url_fetcher(url)
    refusals = [r for r in caplog.records if r.name == "fcb.security"]
    assert len(refusals) == 1 and "refused" in refusals[0].getMessage() and "\n" not in refusals[0].getMessage()


def test_the_log_line_holds_no_login_or_query_string(caplog):
    with caplog.at_level(logging.WARNING, logger="fcb.security"), pytest.raises(RefusedUrl):
        safe_url_fetcher("https://admin:s3cret@internal.example/x.png?token=abc123")
    line = caplog.records[-1].getMessage()
    assert "s3cret" not in line and "abc123" not in line and "internal.example/x.png" in line


def test_bundled_fonts_images_data_addresses_and_relative_names_are_allowed():
    assert check_url(FONT.as_uri()) == FONT.resolve().as_uri()
    assert check_url("instrument-sans.woff2") == FONT.resolve().as_uri()  # relative names are read against the fonts folder
    assert check_url(Path(settings.BASE_DIR, "ui", "static", "ui", "img", "favicon.svg").as_uri()).endswith("favicon.svg")
    assert check_url("data:image/png;base64,AAAA") == "data:image/png;base64,AAAA"


def test_the_fetcher_really_loads_a_bundled_font_and_a_data_address():
    try:
        font = safe_url_fetcher(FONT.as_uri())
        inline = safe_url_fetcher("data:text/plain;base64,aGVsbG8=")
    except (ImportError, OSError):
        pytest.skip("The PDF engine (WeasyPrint with Pango) is not installed on this computer.")
    assert len(font.read()) > 1000 and inline.read() == b"hello"


def test_a_symbolic_link_cannot_lead_out_of_an_allowed_folder(tmp_path, settings):
    allowed, outside = tmp_path / "fonts", tmp_path / "secrets"
    allowed.mkdir()
    outside.mkdir()
    (allowed / "ok.woff2").write_bytes(b"font")
    (outside / "key.txt").write_text("secret", encoding="utf-8")
    try:
        (allowed / "sneaky.txt").symlink_to(outside / "key.txt")
    except OSError:
        pytest.skip("This computer does not allow symbolic links without special rights.")
    settings.PDF_ALLOWED_DIRS = [allowed]
    assert check_url((allowed / "ok.woff2").as_uri())
    with pytest.raises(RefusedUrl):
        check_url((allowed / "sneaky.txt").as_uri())


def test_a_page_that_asks_for_files_and_internal_addresses_gets_none_of_them(pdf_engine, caplog):
    attack = ('<html><body><p>Hello</p><a rel="attachment" href="../../../../manage.py">attached</a>'
              '<a rel="attachment" href="file:///etc/hostname">attached</a><img src="file:///etc/hostname">'
              '<img src="http://169.254.169.254/latest/meta-data/x.png"><link rel="stylesheet" href="http://example.com/x.css">'
              '<div style="background: url(file:///etc/hostname)">x</div></body></html>')
    with caplog.at_level(logging.WARNING, logger="fcb.security"):
        data = render_pdf(attack)
    assert data[:4] == b"%PDF" and b"EmbeddedFile" not in data
    refused = " ".join(r.getMessage() for r in caplog.records if r.name == "fcb.security")
    assert "file:///etc/hostname" in refused and "http://169.254.169.254/latest/meta-data/x.png" in refused and "http://example.com/x.css" in refused


def fonts_were_loaded(urls):
    folder = FONT.parent.resolve().as_uri()
    return all(any(url.startswith(folder) and url.endswith(name) for url in urls) for name in ("instrument-sans.woff2", "bricolage-grotesque.woff2"))


def test_a_real_letter_still_renders_with_its_fonts_and_nothing_is_refused(request_for, office, pdf_engine, caplog, fetched):
    with caplog.at_level(logging.WARNING, logger="fcb.security"):
        assert approvals.decide(office, request_for, "approve") == "approved"
    doc = IssuedDocument.objects.get(request=request_for)
    with doc.file.file.open("rb") as handle:
        assert handle.read(4) == b"%PDF"
    assert fonts_were_loaded(fetched) and not [r for r in caplog.records if r.name == "fcb.security"]


def test_id_cards_still_render_with_their_fonts_and_nothing_is_refused(desk, student, pdf_engine, caplog, fetched):
    with caplog.at_level(logging.WARNING, logger="fcb.security"):
        data = services.id_cards_pdf([student])
    assert data[:4] == b"%PDF" and fonts_were_loaded(fetched)
    assert not [r for r in caplog.records if r.name == "fcb.security"]


# --- the office screens --------------------------------------------------------------------------------------------------------

def test_the_preview_sits_in_a_sandboxed_frame_that_cannot_run_script(desk, student, office_client):
    template = DocumentTemplate.objects.get(key="bonafide")
    page = office_client.get(reverse("services:template", args=[template.pk])).content.decode()
    frame = re.search(r"<iframe[^>]*title=\"Letter preview\"[^>]*>", page).group(0)
    assert re.search(r"\bsandbox\b", frame) and "allow-" not in frame  # a bare sandbox: no script, no forms, no same-origin access
    assert "allow-scripts" not in page and "allow-same-origin" not in frame
    assert "srcdoc=\"&lt;!doctype html&gt;" in frame and "<h1" not in frame  # the letter is escaped into the attribute, never part of the page
    assert "Content-Security-Policy" in frame  # and it carries its own policy: no script, pictures from data: only


def test_a_template_with_script_cannot_be_saved_and_a_clean_one_can(desk, student, office_client):
    template = DocumentTemplate.objects.get(key="bonafide")
    url = reverse("services:template", args=[template.pk])
    fields = {"name": template.name, "page_size": "A4", "signatory_designation": "Head", "signatory_name": "", "is_active": "on", "css": ""}
    page = office_client.post(url, {**fields, "html": "<p>Hi</p><script>alert(1)</script>"})
    template.refresh_from_db()
    assert page.status_code == 200 and "not allowed in a letter" in page.content.decode() and template.version == 1
    page = office_client.post(url, {**fields, "html": "{% load humanize %}<p>Hi</p>"})
    assert "not allowed in a letter" in page.content.decode()
    page = office_client.post(url, {**fields, "html": "<p>Hi {{ student.full_name }}</p>", "css": "p { color: red }"})
    template.refresh_from_db()
    assert page.status_code == 302 and template.version == 2 and "Hi {{ student.full_name }}" in template.html
    page = office_client.post(url, {**fields, "html": "<p>Hi</p>", "css": "</style><script>x</script>"})
    assert "cannot contain" in page.content.decode()


def test_the_preview_panel_says_why_a_letter_was_refused(desk, student, office_client):
    template = DocumentTemplate.objects.get(key="bonafide")
    fields = {"name": template.name, "page_size": "A4", "signatory_designation": "Head", "css": "", "preview": "1",
              "html": "<p>Hi</p><script>alert(1)</script>"}
    page = office_client.post(reverse("services:template", args=[template.pk]) + "?preview=1", fields).content.decode()
    assert "This letter was not previewed or saved." in page and "&lt;script&gt; tag is not allowed" in page
    assert "<iframe" not in page.split('id="tpl-preview"')[1]  # no stale preview is shown next to the reason


def test_the_screen_copy_carries_its_own_fonts_and_policy_but_the_pdf_copy_reads_the_fonts_folder(desk, student):
    template = DocumentTemplate.objects.get(key="bonafide")
    context = services.document_context(student, None, "FCB/T/1", "tok")
    screen = services.render_document(template, context, for_screen=True)
    pdf_page = services.render_document(template, context)
    assert screen.count("data:font/woff2;base64,") == 2 and 'http-equiv="Content-Security-Policy"' in screen
    assert 'url("instrument-sans.woff2")' in pdf_page and "data:font" not in pdf_page and "Content-Security-Policy" not in pdf_page
