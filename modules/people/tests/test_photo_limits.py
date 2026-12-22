"""What stops a huge photo: the limits are settings (`PHOTO_MAX_MB`, `IMAGE_MAX_PIXELS`, `IMAGE_LIBRARY_MAX_MB`), they apply in every form that edits a
teacher (the teacher's own page and the website editor), the refusals are plain sentences, and a new photo is re-saved without hidden details."""
import io
import re
from pathlib import Path

import pytest
from django import forms
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from core import files
from core.tests.samples import jpeg_with_gps, picture
from modules.people.forms import MyProfileForm
from modules.people.models import Faculty

pytestmark = pytest.mark.django_db


def teacher(**changes):
    return Faculty(full_name="Test Teacher", slug="test-teacher", **changes)


def upload(name, data, kind="image/jpeg"):
    return SimpleUploadedFile(name, data, content_type=kind)


def the_photo_error(person):
    with pytest.raises(ValidationError) as caught:
        person.full_clean(exclude=["user"])
    return " ".join(caught.value.message_dict["photo"])


# --- the settings ---------------------------------------------------------------------------------------------------------------

def test_the_limits_are_settings_with_sensible_defaults(settings):
    assert settings.IMAGE_MAX_PIXELS == 40_000_000 and settings.PHOTO_MAX_MB == 5 and settings.IMAGE_LIBRARY_MAX_MB == 10
    assert settings.WAGTAILIMAGES_MAX_UPLOAD_SIZE == 10 * 1024 * 1024 and settings.WAGTAILIMAGES_MAX_IMAGE_PIXELS == 40_000_000
    assert files.photo_max_mb() == 5 and files.max_image_pixels() == 40_000_000


def test_the_core_checks_read_the_settings_at_the_moment_of_the_upload(settings):
    settings.PHOTO_MAX_MB, settings.IMAGE_MAX_PIXELS = 2, 5_000_000
    assert files.photo_max_mb() == 2 and files.max_image_pixels() == 5_000_000


def test_the_wagtail_image_upload_field_uses_the_same_limits(settings):
    """The image library of /cms/ checks an upload with this field (the form around it is Wagtail's own)."""
    from wagtail.images.fields import WagtailImageField

    def sent():
        return upload("small.png", picture("PNG", size=(100, 100)), "image/png")

    WagtailImageField().clean(sent())  # inside both limits
    settings.WAGTAILIMAGES_MAX_IMAGE_PIXELS = 5000
    with pytest.raises(ValidationError, match="too many pixels"):
        WagtailImageField().clean(sent())
    settings.WAGTAILIMAGES_MAX_IMAGE_PIXELS = 40_000_000
    settings.WAGTAILIMAGES_MAX_UPLOAD_SIZE = 100
    with pytest.raises(ValidationError, match="too big"):
        WagtailImageField().clean(sent())


# --- refusals, in plain words ----------------------------------------------------------------------------------------------------

def test_a_photo_over_the_size_limit_is_refused_and_the_sentence_says_the_limit(settings):
    settings.PHOTO_MAX_MB = 1
    person = teacher()
    person.photo = upload("big.jpg", picture("JPEG") + b"\0" * 1_100_000)
    assert "larger than 1 MB" in the_photo_error(person)


def test_a_photo_with_too_many_pixels_is_refused_and_the_sentence_says_the_limit(settings):
    settings.IMAGE_MAX_PIXELS = 10_000
    person = teacher()
    person.photo = upload("wide.jpg", picture("JPEG", size=(200, 200)))
    assert the_photo_error(person) == "That photo is too large (over 0.01 megapixels). Use a smaller one."
    settings.IMAGE_MAX_PIXELS = 40_000_000
    assert files.upload_problem(upload("wide.jpg", picture("JPEG", size=(200, 200))), kinds=("photo",)) is None


def test_something_that_is_not_a_photo_is_refused_even_with_a_photo_name(settings):
    person = teacher()
    person.photo = upload("fake.jpg", b"<html><script>alert(1)</script></html>")
    assert the_photo_error(person) == "Upload a photo (JPG or PNG)."


def test_a_photo_of_the_right_size_passes(settings):
    person = teacher()
    person.photo = upload("fine.jpg", picture("JPEG", size=(400, 400)))
    person.full_clean(exclude=["user"])


def test_the_teachers_own_page_uses_the_setting_too(settings):
    settings.PHOTO_MAX_MB = 1
    form = MyProfileForm({"bio": "", "orcid": "", "areas_text": "", "publications_text": ""},
                         {"photo": upload("big.jpg", picture("JPEG") + b"\0" * 1_100_000)}, instance=teacher())
    assert not form.is_valid() and "larger than 1 MB" in " ".join(form.errors["photo"])


def test_the_website_editors_form_refuses_it_as_well(settings):
    """The snippet form of /cms/ is a plain model form: the model's own check is what stops the photo there."""
    settings.PHOTO_MAX_MB = 1
    form_class = forms.modelform_factory(Faculty, fields=["full_name", "slug", "photo"])
    form = form_class({"full_name": "Test Teacher", "slug": "test-teacher"}, {"photo": upload("big.jpg", picture("JPEG") + b"\0" * 1_100_000)})
    assert not form.is_valid() and "larger than 1 MB" in " ".join(form.errors["photo"])


def test_a_photo_that_was_saved_earlier_is_not_checked_again(settings, db):
    person = teacher()
    person.photo = upload("fine.jpg", picture("JPEG", size=(400, 400)))
    person.save()
    settings.PHOTO_MAX_MB, settings.IMAGE_MAX_PIXELS = 0, 10  # limits that would refuse it now: the saved file is left alone
    person.refresh_from_db()
    person.full_clean(exclude=["user"])


# --- a new photo is re-saved ------------------------------------------------------------------------------------------------------

def test_a_new_photo_is_saved_under_a_random_name_without_gps_or_camera_details(db):
    data = jpeg_with_gps()
    assert b"SnoopCam" in data and b"Exif" in data
    person = teacher()
    person.photo = upload("Asha Rao selfie.jpg", data)
    person.save()
    assert re.fullmatch(r"faculty/[0-9a-f]{32}\.jpg", person.photo.name)
    stored = Path(person.photo.path).read_bytes()
    with Image.open(io.BytesIO(stored)) as image:
        assert not dict(image.getexif()) and image.size == (20, 40)  # turned upright, details gone
    assert b"SnoopCam" not in stored


def test_a_photo_that_was_already_re_saved_is_not_re_saved_a_second_time(db):
    """The teacher's own page returns a clean copy; saving the model must not run the picture through the encoder again."""
    from core.files import sanitised

    clean = sanitised(upload("x.jpg", picture("JPEG", size=(300, 300))))
    name, data = clean.name, clean.read()
    clean.seek(0)
    person = teacher()
    person.photo = clean
    person.save()
    assert person.photo.name == f"faculty/{name}" and Path(person.photo.path).read_bytes() == data


def test_a_photo_saved_with_field_file_save_is_stored_as_given(db):
    """Seeds and imports store through `photo.save(...)`, which is the storage's own path; it is not a form upload."""
    person = teacher()
    person.photo.save("seed.png", SimpleUploadedFile("seed.png", picture("PNG", size=(50, 50)), content_type="image/png"), save=True)
    assert person.photo.name.startswith("faculty/seed")
