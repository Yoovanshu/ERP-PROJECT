"""Private files and every place that takes an upload: the download headers, each form's checks and the settings."""
import io
import os
import re
import stat

import pytest
from django.conf import settings
from django.core.signals import request_finished
from django.db import close_old_connections
from django.urls import reverse
from PIL import Image

from core.models import StoredFile

from .samples import HEIC, HTML, PDF, jpeg_with_gps, picture, small_xlsx, upload, zipped


@pytest.mark.skipif(os.name != "posix", reason="File modes mean something only on Linux and macOS.")
def test_a_new_private_file_is_readable_by_the_server_user_and_its_group_only(db):
    stored = StoredFile.from_upload(upload("a.pdf", PDF))
    assert stat.S_IMODE(os.stat(stored.file.path).st_mode) == 0o640
    assert stat.S_IMODE(os.stat(os.path.dirname(stored.file.path)).st_mode) == 0o750
    assert settings.FILE_UPLOAD_PERMISSIONS == 0o640 and settings.FILE_UPLOAD_DIRECTORY_PERMISSIONS == 0o750


# --- the download ----------------------------------------------------------------------------------------------------

@pytest.fixture
def owner_client(client, student):
    client.force_login(student.user)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    return client


def fetch(client, stored):
    response = client.get(reverse("core:stored_file", args=[stored.pk]))
    body = b"".join(response.streaming_content) if response.streaming else response.content
    request_finished.disconnect(close_old_connections)  # closing the response must not close the test's database connection (PostgreSQL ends the test's transaction)
    try:
        response.close()
    finally:
        request_finished.connect(close_old_connections)
    return response, body


def test_the_download_names_the_file_safely_even_when_the_name_has_quotes_and_non_ascii(owner_client, student):
    stored = StoredFile.from_upload(upload("receipt.pdf", PDF), owner=student.user)
    for name in ('Receipt "final" \u2013 \u092e\u0947\u0930\u093e.pdf', 'plain "quoted".pdf', 'bad\r\nX-Evil: 1\r\n.pdf', "a\\b\\c.pdf"):
        StoredFile.objects.filter(pk=stored.pk).update(original_name=name)  # rows saved before the name clean-up rule
        response, body = fetch(owner_client, stored)
        header = response["Content-Disposition"]
        assert response.status_code == 200 and body == PDF
        assert "\r" not in header and "\n" not in header and "X-Evil" not in response.headers
        assert header.startswith("inline; filename") and header.count('"') % 2 == 0
        if "\u092e" in name:
            assert "filename*=utf-8''" in header and "%E0%A4%AE" in header


def test_only_a_pdf_or_a_photo_opens_in_the_browser(owner_client, student):
    pdf = StoredFile.from_upload(upload("a.pdf", PDF), owner=student.user)
    png = StoredFile.from_upload(upload("a.png", picture("PNG")), owner=student.user)
    sheet = StoredFile.from_upload(upload("a.csv", b"name,email\nA,a@example.com\n"), owner=student.user)
    assert fetch(owner_client, pdf)[0]["Content-Disposition"].startswith("inline")
    assert fetch(owner_client, png)[0]["Content-Disposition"].startswith("inline")
    csv_response = fetch(owner_client, sheet)[0]
    assert csv_response["Content-Disposition"].startswith("attachment") and csv_response["Content-Type"] == "application/octet-stream"
    for mime in ("text/html", "image/svg+xml", "application/javascript", ""):  # rows saved before the type was read from the bytes
        StoredFile.objects.filter(pk=png.pk).update(mime=mime)
        response = fetch(owner_client, png)[0]
        assert response["Content-Disposition"].startswith("attachment") and response["Content-Type"] == "application/octet-stream"


def test_a_private_file_carries_the_lockdown_headers(owner_client, student):
    response = fetch(owner_client, StoredFile.from_upload(upload("a.pdf", PDF), owner=student.user))[0]
    assert response["Cache-Control"] == "private, no-store"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Cross-Origin-Resource-Policy"] == "same-origin"
    policy = response["Content-Security-Policy"]
    assert "default-src 'none'" in policy and "object-src 'self'" in policy and "sandbox" not in policy  # sandbox breaks the PDF viewer


def test_the_permission_check_still_decides_who_may_open_a_file(client, student, make_user):
    stored = StoredFile.from_upload(upload("a.pdf", PDF), owner=student.user)
    assert client.get(reverse("core:stored_file", args=[stored.pk])).status_code == 302  # not signed in: sent to sign in
    client.force_login(make_user("other@test.example", "student"))
    assert client.get(reverse("core:stored_file", args=[stored.pk])).status_code == 403


# --- every place that takes an upload goes through upload_problem --------------------------------------------------------

def test_the_booking_report_photo_is_checked(db):
    from modules.bookings.forms import ReportForm

    data = {"attendance": 30, "summary": "It went well."}
    bad = ReportForm(data, {"photos": upload("hall.jpg", HTML, "image/jpeg")})
    assert not bad.is_valid() and "photos" in bad.errors
    assert ReportForm(data, {"photos": upload("hall.jpg", picture("JPEG"), "image/jpeg")}).is_valid()


def test_the_student_import_accepts_only_a_sheet(db):
    from modules.people.forms import ImportForm

    assert not ImportForm({}, {"file": upload("students.csv", PDF, "text/csv")}).is_valid()
    assert not ImportForm({}, {"file": upload("students.csv", HTML, "text/csv")}).is_valid()
    assert ImportForm({}, {"file": upload("students.csv", b"name,email\nA,a@example.com\n", "text/csv")}).is_valid()
    assert ImportForm({}, {"file": upload("students.xlsx", small_xlsx())}).is_valid()


def test_the_import_reads_a_csv_saved_by_excel_on_windows_and_a_real_workbook(db):
    from modules.people import services

    rows = services.read_rows(upload("students.csv", "name,email\nZo\xeb,zoe@example.com\n".encode("cp1252")))
    assert rows == [{"name": "Zo\xeb", "email": "zoe@example.com"}]
    assert services.read_rows(upload("students.bin", small_xlsx())) == []  # the kind is read from the bytes, not the name
    with pytest.raises(ValueError):
        services.read_rows(upload("students.xlsx", zipped({"[Content_Types].xml": "<Types/>", "xl/workbook.xml": "not xml"})))


def test_a_faculty_photo_is_checked_cleaned_and_renamed(db):
    from modules.people.forms import MyProfileForm
    from modules.people.models import Faculty

    person = Faculty.objects.create(full_name="Meera Test", designation="assistant_professor")
    bad = MyProfileForm({"bio": "x"}, {"photo": upload("me.jpg", HTML, "image/jpeg")}, instance=person)
    assert not bad.is_valid() and "photo" in bad.errors
    good = MyProfileForm({"bio": "x"}, {"photo": upload("../../me.jpg", jpeg_with_gps(), "image/jpeg")}, instance=person)
    assert good.is_valid(), good.errors
    photo = good.cleaned_data["photo"]
    assert re.fullmatch(r"[0-9a-f]{32}\.jpg", photo.name)
    assert not Image.open(io.BytesIO(photo.read())).getexif().get_ifd(0x8825)


def test_a_faculty_photo_is_saved_under_a_random_name(db):
    from modules.people.forms import MyProfileForm
    from modules.people.models import Faculty

    person = Faculty.objects.create(full_name="Meera Test", designation="assistant_professor")
    form = MyProfileForm({"bio": "x"}, {"photo": upload("../../Meera's photo.jpg", jpeg_with_gps(), "image/jpeg")}, instance=person)
    assert form.is_valid(), form.errors
    saved = form.save()
    assert re.fullmatch(r"faculty/[0-9a-f]{32}\.jpg", saved.photo.name)
    with saved.photo.open("rb") as handle:
        assert not Image.open(io.BytesIO(handle.read())).getexif().get_ifd(0x8825)


def test_the_student_import_page_says_why_a_file_was_refused(client, office):
    client.force_login(office)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    url = reverse("people:import")
    page = client.post(url, {"file": upload("students.csv", PDF, "text/csv")}).content.decode()
    assert "Upload a spreadsheet (Excel or CSV)." in page
    broken = zipped({"[Content_Types].xml": "<Types/>", "xl/workbook.xml": "not xml"})
    page = client.post(url, {"file": upload("students.xlsx", broken)}).content.decode()
    assert "That Excel file could not be read" in page


def test_profile_builder_file_answers_are_checked(owner_client, student):
    from modules.profiles.models import FormField, FormSchema, FormSection

    schema = FormSchema.objects.create(name="Test profile", lineage="test", status="published", published_at=student.created_at)
    schema.audience_types.add(student.student_type_id)
    section = FormSection.objects.create(schema=schema, title="Documents")
    FormField.objects.create(section=section, key="photo", label="Photo", field_type="photo")
    FormField.objects.create(section=section, key="proof", label="Proof", field_type="file")
    url = reverse("profiles:answer")

    def send(key, item):
        response = owner_client.post(url, {"key": key, "file": item})
        return response.content.decode()

    assert "Upload a photo (JPG or PNG)." in send("photo", upload("me.jpg", HTML, "image/jpeg"))
    assert "Upload a photo (JPG or PNG)." in send("photo", upload("me.heic", HEIC, "image/heic"))
    assert "Upload a PDF or photo" in send("proof", upload("proof.pdf", HTML, "application/pdf"))
    assert "larger than 5 MB" in send("proof", upload("proof.pdf", PDF + b"0" * (6 * 1024 * 1024), "application/pdf"))
    assert "Upload a" not in send("photo", upload("me.jpg", picture("JPEG"), "image/jpeg"))
    assert "Upload a" not in send("proof", upload("proof.pdf", PDF, "application/pdf"))
    assert StoredFile.objects.filter(owner=student.user).count() == 2


# --- settings --------------------------------------------------------------------------------------------------------

def test_wagtail_takes_no_svg_and_limits_size_and_pixels():
    assert "svg" not in settings.WAGTAILIMAGES_EXTENSIONS
    assert settings.WAGTAILIMAGES_MAX_UPLOAD_SIZE == 10 * 1024 * 1024 and settings.WAGTAILIMAGES_MAX_IMAGE_PIXELS == 40_000_000
    assert settings.WAGTAILDOCS_INLINE_CONTENT_TYPES == ["application/pdf"]
    assert not {"html", "htm", "svg", "js", "xml"} & set(settings.WAGTAILDOCS_EXTENSIONS)
