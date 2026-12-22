"""The student's photo on the ID card drawn in the browser is a small WebP copy; the print file and the letters keep the photo as it was uploaded."""
import base64
import io
from types import SimpleNamespace

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from core import thumbs
from core.models import StoredFile
from modules.services import services


def noisy_jpeg(size=(1600, 2000)):
    out = io.BytesIO()
    Image.effect_noise(size, 60).convert("RGB").save(out, "JPEG", quality=90)
    return out.getvalue()


@pytest.fixture
def with_photo(student):
    data = noisy_jpeg()
    student.photo = StoredFile.from_upload(SimpleUploadedFile("me.jpg", data, content_type="image/jpeg"), owner=student.user)
    student.save(update_fields=["photo"])
    return student, data


def decoded(address):
    return Image.open(io.BytesIO(base64.b64decode(address.split(",", 1)[1])))


def test_without_a_size_the_photo_is_the_upload_as_it_was(with_photo):
    student, _ = with_photo
    address = services.photo_data_uri(student)
    with student.photo.file.open("rb") as stored:  # the private copy, which the upload checks have already re-saved without hidden details
        assert address.startswith("data:image/jpeg;base64,") and base64.b64decode(address.split(",", 1)[1]) == stored.read()


def test_with_a_size_the_photo_is_a_small_webp_cut_to_the_card_shape(with_photo):
    student, data = with_photo
    address = services.photo_data_uri(student, 384)
    assert address.startswith("data:image/webp;base64,") and len(address) < len(data) / 10
    with decoded(address) as image:
        assert image.format == "WEBP" and image.size == (320, 384) and not image.getexif()


def test_the_print_file_keeps_the_original_and_the_screen_card_gets_the_small_one(with_photo):
    student, data = with_photo
    document = SimpleNamespace(verify_token="abc123")
    printed, shown = services.card_context(student, document), services.card_context(student, document, screen=True)
    assert printed["photo"] == services.photo_data_uri(student) and printed["photo"].startswith("data:image/jpeg")
    assert shown["photo"].startswith("data:image/webp") and len(shown["photo"]) < len(printed["photo"]) / 10


def test_if_the_small_copy_cannot_be_made_the_original_is_used(with_photo, monkeypatch):
    student, data = with_photo
    monkeypatch.setattr(thumbs, "data_uri", lambda *a, **k: "")
    assert services.photo_data_uri(student, 384) == services.photo_data_uri(student)


def test_the_small_copy_is_never_written_to_the_public_media_folder(with_photo, settings):
    from pathlib import Path

    student, _ = with_photo
    before = sorted(Path(settings.MEDIA_ROOT).rglob("*")) if Path(settings.MEDIA_ROOT).exists() else []
    services.photo_data_uri(student, 384)
    assert (sorted(Path(settings.MEDIA_ROOT).rglob("*")) if Path(settings.MEDIA_ROOT).exists() else []) == before


def test_a_student_without_a_photo_gets_nothing(student):
    assert services.photo_data_uri(student, 384) == "" and services.photo_data_uri(student) == ""


def test_the_desk_draws_the_card_with_a_small_photo_that_has_its_size_and_async_decoding(client, with_photo, desk):
    student, data = with_photo
    client.force_login(student.user)
    html = client.get(reverse("services:desk")).content.decode()
    tag = next(piece for piece in html.split("<img ") if piece.startswith('class="idcard__photo"'))
    assert 'src="data:image/webp;base64,' in tag and 'width="320" height="384"' in tag and 'decoding="async"' in tag and 'loading="eager"' in tag
    assert len(html) < len(data) / 4  # the page is a few dozen kilobytes, not the megabytes of the upload
