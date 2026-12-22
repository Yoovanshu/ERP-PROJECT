"""The letterhead logo in PDFs and the logo in HTML emails: used when uploaded, and everything still works with none."""
import base64
import os
import re

import pytest
from django.core import mail

from core import brand, outbox
from core.pdf import PdfEngineMissing, render_pdf
from modules.services import services
from modules.services.models import DocumentTemplate


@pytest.fixture
def pdf_engine():
    try:
        render_pdf("<p>x</p>")
    except PdfEngineMissing:
        if os.environ.get("FCB_REQUIRE_PDF"):
            raise
        pytest.skip("The PDF engine (WeasyPrint with Pango) is not installed on this computer.")


def letter():
    return services.render_document(DocumentTemplate(key="t", name="Test letter", html="<p>Hello there</p>"), {"serial_no": "FCB/T/1"})


def test_with_no_letterhead_logo_the_letter_draws_the_shipped_mark(brand_row):
    page = letter()
    assert 'class="logo"' not in page and "<svg viewBox" in page and brand.letterhead_logo() == ""


def test_the_uploaded_letterhead_logo_is_written_into_the_letter_as_a_data_address(brand_row, picture):
    brand_row.logo_letterhead = picture("Letterhead")
    brand_row.save()
    page = letter()
    found = re.search(r'<img class="logo" src="(data:image/png;base64,[^"]+)" alt="">', page)
    assert found and "<svg viewBox" not in page
    assert base64.b64decode(found.group(1).split(",", 1)[1])[:8] == b"\x89PNG\r\n\x1a\n"
    assert "/media/" not in page and "http" not in found.group(1)  # nothing is loaded from the web or from the media folder


def test_the_letterhead_logo_passes_the_pdf_loader_and_the_pdf_is_made(brand_row, picture, pdf_engine, caplog):
    brand_row.logo_letterhead = picture("Letterhead")
    brand_row.save()
    pdf = render_pdf(letter())
    assert pdf.startswith(b"%PDF") and "refused to load" not in caplog.text


def test_a_letter_still_becomes_a_pdf_with_no_logo_and_with_no_brand_row_at_all(db, pdf_engine):
    assert render_pdf(letter()).startswith(b"%PDF")


def test_a_letterhead_logo_that_cannot_be_read_gives_the_shipped_mark(brand_row, picture):
    brand_row.logo_letterhead = picture("Letterhead")
    brand_row.save()
    brand_row.logo_letterhead.file.storage.delete(brand_row.logo_letterhead.file.name)
    assert 'class="logo"' not in letter()


def test_the_letter_preview_keeps_its_strict_policy_with_a_logo(brand_row, picture):
    brand_row.logo_letterhead = picture("Letterhead")
    brand_row.save()
    page = services.render_document(DocumentTemplate(key="t", name="T", html="<p>Hi</p>"), {"serial_no": "S"}, for_screen=True)
    assert "img-src data:" in page and 'src="data:image/png;base64,' in page


# --- email ---------------------------------------------------------------------------------------------------------

def test_an_html_email_gets_the_logo_header_with_a_full_web_address(brand_row, picture, settings):
    brand_row.logo_email = picture("Email")
    brand_row.save()
    outbox.queue_email("amit@test.example", "Hello", "Plain words", html="<p>Rich words</p>")
    html = mail.outbox[0].alternatives[0][0]
    found = re.match(r'<div style="padding:0 0 16px"><img src="([^"]+)" alt="Faculty of Commerce and Business"', html)
    assert found and re.fullmatch(re.escape(settings.SITE_URL) + r"/media/images/Email[^/]*\.png", found.group(1))
    assert html.endswith("<p>Rich words</p>") and mail.outbox[0].body == "Plain words"


def test_a_plain_text_email_never_gets_the_logo(brand_row, picture):
    brand_row.logo_email = picture("Email")
    brand_row.save()
    outbox.queue_email("amit@test.example", "Hello", "Plain words")
    assert mail.outbox[0].alternatives == [] and mail.outbox[0].body == "Plain words"


def test_an_html_email_with_no_logo_is_sent_unchanged(brand_row):
    outbox.queue_email("amit@test.example", "Hello", "Plain words", html="<p>Rich words</p>")
    assert mail.outbox[0].alternatives[0][0] == "<p>Rich words</p>"


def test_an_html_email_still_goes_out_when_the_brand_cannot_be_read(db, monkeypatch):
    def broken():
        raise RuntimeError("brand unavailable")

    monkeypatch.setattr(brand._provider, "email_logo_absolute_url", broken)
    outbox.queue_email("amit@test.example", "Hello", "Plain words", html="<p>Rich words</p>")
    assert mail.outbox[0].alternatives[0][0] == "<p>Rich words</p>"


def test_the_logo_address_cannot_add_markup_to_an_email(monkeypatch):
    monkeypatch.setattr(brand, "email_logo_url", lambda: 'https://x.example/a.png"><script>alert(1)</script>')
    assert "<script>" not in brand.email_html("<p>Hi</p>")


def test_core_works_with_no_provider_at_all(monkeypatch):
    monkeypatch.setattr(brand, "_provider", None)
    assert brand.letterhead_logo() == "" and brand.email_logo_url() == "" and brand.email_html("<p>Hi</p>") == "<p>Hi</p>"
