"""Small cached WebP copies of public pictures (core/thumbs.py and the `thumb_img` tag): made once, cached, rotated the way the camera meant,
stripped of metadata, never larger than the original, never touching the original, and the original's address on any failure."""
import io
import os
import time
from pathlib import Path

import pytest
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.template import Context, Template
from PIL import Image, ImageCms

from core import thumbs
from core.tests.samples import jpeg_with_gps, picture
from modules.people.models import Faculty


@pytest.fixture(autouse=True)
def forget_failures():
    thumbs._FAILED.clear()


def make_person(data, name="photo.jpg", slug="dr-test"):
    """An unsaved teacher whose photo file has been written to the (throwaway) media folder."""
    person = Faculty(full_name="Test Teacher", slug=slug)
    person.photo.save(name, ContentFile(data), save=False)
    return person


def disk_path(url):
    return Path(settings.MEDIA_ROOT) / url.removeprefix(settings.MEDIA_URL)


def open_thumb(thumb):
    return Image.open(disk_path(thumb.url))


def two_colours(orientation=None, size=(200, 100), icc=None):
    """Red on the left half, blue on the right, as a JPEG that may carry an EXIF orientation, a camera name and a colour profile."""
    image = Image.new("RGB", size, (220, 20, 20))
    image.paste((20, 20, 220), (size[0] // 2, 0, size[0], size[1]))
    exif = Image.Exif()
    exif[0x010F] = "SnoopCam"
    if orientation:
        exif[0x0112] = orientation
    out = io.BytesIO()
    extra = {"icc_profile": icc} if icc else {}
    image.save(out, "JPEG", quality=95, exif=exif, **extra)
    return out.getvalue()


# --- sizes and names -------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("shown, made", [(1, 96), (56, 96), (96, 96), (97, 192), (120, 192), (192, 192), (193, 384), (500, 384)])
def test_a_size_asked_for_becomes_the_next_size_up_of_96_192_or_384(shown, made):
    assert thumbs.bucket(shown) == made


def test_the_name_comes_from_the_original_path_the_size_and_the_modified_time():
    first = thumbs.thumb_name("faculty/abc.jpg", 96, 1000)
    assert first.startswith("thumbs/faculty/abc-") and first.endswith("-96-1000.webp")
    assert thumbs.thumb_name("faculty/abc.jpg", 192, 1000) != first and thumbs.thumb_name("faculty/abc.jpg", 96, 1001) != first
    assert thumbs.thumb_name("faculty/abc.png", 96, 1000) != first  # the same stem with another ending is another picture
    assert thumbs.thumb_name("other/abc.jpg", 96, 1000) != first


def test_a_name_with_spaces_or_odd_letters_gets_a_name_the_storage_will_not_change():
    name = thumbs.thumb_name("faculty/Dr Asha Rao (final).JPG", 96, 5)
    assert name == name.encode("ascii").decode() and " " not in name and "(" not in name


# --- making one ------------------------------------------------------------------------------------------------------------------

def test_it_makes_a_square_webp_of_the_asked_size_under_the_thumbs_folder(settings):
    person = make_person(picture("JPEG", size=(800, 600)))
    thumb = thumbs.thumbnail(person.photo, 96)
    assert thumb.resized and thumb.url.startswith(settings.MEDIA_URL + "thumbs/faculty/") and thumb.url.endswith(".webp")
    with open_thumb(thumb) as image:
        assert image.format == "WEBP" and image.size == (96, 96)
    assert thumbs.thumbnail(person.photo, 300).url != thumb.url
    with open_thumb(thumbs.thumbnail(person.photo, 300)) as image:
        assert image.size == (384, 384)


def test_a_picture_smaller_than_the_size_is_not_enlarged():
    person = make_person(picture("PNG", size=(50, 70)))
    with open_thumb(thumbs.thumbnail(person.photo, 192)) as image:
        assert image.size == (50, 50)


def test_the_second_ask_uses_the_file_on_disk_and_does_not_make_it_again(monkeypatch):
    person = make_person(picture("JPEG", size=(300, 300)))
    first = thumbs.thumbnail(person.photo, 96)
    path = disk_path(first.url)
    stamp = path.stat().st_mtime_ns
    monkeypatch.setattr(thumbs, "render_webp", lambda *a, **k: pytest.fail("made again"))
    again = thumbs.thumbnail(person.photo, 96)
    assert again == first and path.stat().st_mtime_ns == stamp


def test_a_changed_original_gets_a_new_thumbnail_and_the_old_one_stays():
    person = make_person(picture("JPEG", size=(300, 300)))
    first = thumbs.thumbnail(person.photo, 96)
    later = time.time() + 120
    os.utime(person.photo.path, (later, later))
    second = thumbs.thumbnail(person.photo, 96)
    assert second.url != first.url and disk_path(first.url).exists() and disk_path(second.url).exists()


def test_it_never_touches_the_original_upload():
    data = jpeg_with_gps()
    person = make_person(data)
    before = (Path(person.photo.path).read_bytes(), Path(person.photo.path).stat().st_mtime_ns)
    thumbs.thumbnail(person.photo, 96)
    thumbs.thumbnail(person.photo, 384)
    assert (Path(person.photo.path).read_bytes(), Path(person.photo.path).stat().st_mtime_ns) == before
    assert before[0] == data


def test_the_camera_rotation_is_applied_before_the_square_is_cut():
    """200 x 100 with orientation 6 is shown rotated a quarter turn, so the red half is the top. Cut as stored, the left half would be red."""
    person = make_person(two_colours(orientation=6))
    with open_thumb(thumbs.thumbnail(person.photo, 96)) as image:
        rgb = image.convert("RGB")
        top, bottom = rgb.getpixel((48, 6)), rgb.getpixel((48, 90))
        left, right = rgb.getpixel((6, 48)), rgb.getpixel((90, 48))
    assert top[0] > 150 > top[2] and bottom[2] > 150 > bottom[0]  # red above blue
    assert abs(left[0] - right[0]) < 60 and abs(left[2] - right[2]) < 60  # no left and right difference left over


def test_a_picture_with_no_orientation_is_cut_as_it_is():
    person = make_person(two_colours(orientation=None))
    with open_thumb(thumbs.thumbnail(person.photo, 96)) as image:
        rgb = image.convert("RGB")
        assert rgb.getpixel((6, 48))[0] > 150 and rgb.getpixel((90, 48))[2] > 150  # red left, blue right


def test_every_piece_of_metadata_is_dropped_from_the_thumbnail():
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    data = jpeg_with_gps()
    assert b"SnoopCam" in data
    for source in (data, two_colours(orientation=6, icc=profile)):
        person = make_person(source, name="meta.jpg")
        thumb = thumbs.thumbnail(person.photo, 192)
        raw = disk_path(thumb.url).read_bytes()
        with Image.open(io.BytesIO(raw)) as image:
            assert not image.getexif() and "icc_profile" not in image.info and "exif" not in image.info and "xmp" not in image.info
        assert b"SnoopCam" not in raw and b"ICCP" not in raw and b"EXIF" not in raw and b"XMP" not in raw
        thumbs._FAILED.clear()


def test_a_photo_that_carries_a_colour_profile_keeps_its_colours():
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    person = make_person(two_colours(icc=profile))
    with open_thumb(thumbs.thumbnail(person.photo, 96)) as image:
        red = image.convert("RGB").getpixel((6, 48))
    assert red[0] > 150 and red[1] < 80 and red[2] < 80


def test_a_transparent_png_keeps_its_transparency():
    person = make_person(picture("PNG", size=(120, 120), mode="RGBA"), name="logo.png")
    with open_thumb(thumbs.thumbnail(person.photo, 96)) as image:
        assert image.mode == "RGBA" and image.getpixel((48, 48))[3] == 0


# --- the original's address on any failure -----------------------------------------------------------------------------------------

def test_a_damaged_file_falls_back_to_the_original_and_is_not_tried_again(monkeypatch):
    person = make_person(b"this is not a picture at all", name="broken.jpg")
    thumb = thumbs.thumbnail(person.photo, 96)
    assert not thumb.resized and thumb.url == person.photo.url
    monkeypatch.setattr(thumbs, "render_webp", lambda *a, **k: pytest.fail("tried again"))
    assert thumbs.thumbnail(person.photo, 96) == thumb


def test_a_cut_off_file_falls_back_to_the_original():
    whole = picture("JPEG", size=(400, 400))
    person = make_person(whole[: len(whole) // 3], name="cut.jpg")
    thumb = thumbs.thumbnail(person.photo, 96)
    assert not thumb.resized and thumb.url == person.photo.url


def test_a_missing_file_falls_back_to_the_original_address():
    person = make_person(picture("JPEG", size=(100, 100)), name="gone.jpg")
    address = person.photo.url
    Path(person.photo.path).unlink()
    thumb = thumbs.thumbnail(person.photo, 96)
    assert thumb == thumbs.Thumb(address, False)


def test_a_picture_over_the_pixel_limit_falls_back_to_the_original(settings):
    settings.IMAGE_MAX_PIXELS = 1000
    person = make_person(picture("JPEG", size=(100, 100)), name="big.jpg")
    thumb = thumbs.thumbnail(person.photo, 96)
    assert not thumb.resized and thumb.url == person.photo.url


def test_a_failure_while_writing_falls_back_to_the_original(monkeypatch):
    person = make_person(picture("JPEG", size=(200, 200)), name="w.jpg")
    monkeypatch.setattr(thumbs, "_write", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    thumb = thumbs.thumbnail(person.photo, 96)
    assert not thumb.resized and thumb.url == person.photo.url


def test_a_storage_that_is_not_a_folder_falls_back_to_the_original(monkeypatch):
    person = make_person(picture("JPEG", size=(200, 200)), name="s.jpg")
    monkeypatch.setattr(FileSystemStorage, "path", lambda self, name: (_ for _ in ()).throw(NotImplementedError()))
    assert not thumbs.thumbnail(person.photo, 96).resized


def test_no_file_gives_an_empty_address_and_never_raises():
    assert thumbs.thumbnail(Faculty(full_name="No Photo").photo, 96) == thumbs.Thumb("", False)
    assert thumbs.thumbnail(None, 96) == thumbs.Thumb("", False)


def test_a_failure_logs_no_file_name(caplog):
    person = make_person(b"not a picture", name="Asha_Rao_passport.jpg")
    with caplog.at_level("WARNING", logger="fcb.thumbs"):
        thumbs.thumbnail(person.photo, 96)
    text = " ".join(record.getMessage() for record in caplog.records)
    assert "could not be made" in text and "asha" not in text.lower() and "passport" not in text.lower()


def test_a_half_written_file_is_never_left_behind_if_the_write_fails(monkeypatch):
    person = make_person(picture("JPEG", size=(200, 200)), name="h.jpg")
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("no")))
    thumbs.thumbnail(person.photo, 96)
    folder = Path(settings.MEDIA_ROOT) / "thumbs" / "faculty"
    assert not [item for item in folder.glob("*") if item.name.startswith("h-")] and not list(folder.glob(".*.tmp"))


# --- other shapes and the data address -----------------------------------------------------------------------------------------

def test_the_data_address_is_a_webp_cut_to_the_shape_asked_for():
    import base64

    address = thumbs.data_uri(io.BytesIO(picture("JPEG", size=(900, 900))), 384, ratio=(5, 6))
    assert address.startswith("data:image/webp;base64,")
    with Image.open(io.BytesIO(base64.b64decode(address.split(",", 1)[1]))) as image:
        assert image.format == "WEBP" and image.size == (320, 384)


def test_the_data_address_is_empty_for_a_file_that_cannot_be_read(tmp_path):
    assert thumbs.data_uri(io.BytesIO(b"nothing"), 384) == ""


def test_the_data_address_writes_nothing_to_disk():
    before = set(Path(settings.MEDIA_ROOT).rglob("*")) if Path(settings.MEDIA_ROOT).exists() else set()
    thumbs.data_uri(io.BytesIO(picture("JPEG", size=(400, 400))), 192)
    after = set(Path(settings.MEDIA_ROOT).rglob("*")) if Path(settings.MEDIA_ROOT).exists() else set()
    assert after == before


# --- finding the thumbnails of one upload (for the sealed folder) -------------------------------------------------------------------

def test_the_thumbnails_of_one_upload_are_found_and_those_of_another_are_not():
    one, other = make_person(picture("JPEG", size=(300, 300)), name="same.jpg"), make_person(picture("JPEG", size=(300, 300)), name="same.jpg")
    assert one.photo.name != other.photo.name  # the storage gave the second one another name
    thumbs.thumbnail(one.photo, 96)
    thumbs.thumbnail(one.photo, 384)
    thumbs.thumbnail(other.photo, 96)
    found = thumbs.thumbnail_paths(one.photo.name, one.photo.storage)
    assert len(found) == 2 and all(path.suffix == ".webp" and path.exists() for path in found)
    assert len(thumbs.thumbnail_paths(other.photo.name, other.photo.storage)) == 1
    assert thumbs.thumbnail_paths("faculty/never-made.jpg", one.photo.storage) == []


# --- the template tag ----------------------------------------------------------------------------------------------------------

def render(person, *args):
    return Template("{% thumb_img person.photo " + args[0] + " %}").render(Context({"person": person}))


def test_the_tag_writes_size_srcset_dimensions_lazy_loading_and_async_decoding():
    person = make_person(picture("JPEG", size=(800, 800)))
    html = render(person, '56 alt="Photo of Dr. Test" css_class="x"')
    assert html.startswith("<img ") and 'src="/media/thumbs/faculty/' in html and "-96-" in html
    assert 'srcset="/media/thumbs/faculty/' in html and "-192-" in html and html.count(" 2x\"") == 1
    assert 'width="56" height="56"' in html and 'alt="Photo of Dr. Test"' in html and 'class="x"' in html
    assert 'loading="lazy"' in html and 'decoding="async"' in html and "fetchpriority" not in html


def test_the_big_photo_at_the_top_of_a_page_loads_at_once_with_high_priority():
    person = make_person(picture("JPEG", size=(800, 800)))
    html = render(person, '120 alt="Photo of Dr. Test" priority=True')
    assert 'loading="eager"' in html and 'fetchpriority="high"' in html and 'decoding="async"' in html and "lazy" not in html
    assert 'width="120" height="120"' in html and "-192-" in html and "-384-" in html


def test_the_tag_falls_back_to_the_original_with_the_same_attributes():
    person = make_person(b"not a picture", name="bad.jpg")
    html = render(person, '56 alt=""')
    assert f'src="{person.photo.url}"' in html and "srcset" not in html
    assert 'width="56" height="56"' in html and 'loading="lazy"' in html and 'decoding="async"' in html


def test_the_tag_writes_nothing_for_a_person_without_a_photo():
    assert render(Faculty(full_name="No Photo"), '56 alt=""') == ""


def test_the_alt_text_from_a_variable_is_escaped():
    person = make_person(picture("JPEG", size=(300, 300)))
    html = Template("{% thumb_img person.photo 56 alt=words %}").render(Context({"person": person, "words": 'Dr. "Q" <b>'}))
    assert "<b>" not in html and "&lt;b&gt;" in html and "&quot;Q&quot;" in html


# --- anonymising a person seals the thumbnails with the photo --------------------------------------------------------------------

def test_anonymising_a_teacher_moves_the_thumbnails_of_the_photo_into_the_sealed_folder_too(demo_people, officer, django_capture_on_commit_callbacks):
    from django.core.files.uploadedfile import SimpleUploadedFile

    from core import personal_data
    from core.personal_files import sealed_root

    teacher = demo_people["faculty@fcb.example"]
    person = teacher.faculty
    person.photo.save("meera.png", SimpleUploadedFile("meera.png", picture("PNG", size=(300, 300)), content_type="image/png"), save=True)
    other = Faculty.objects.exclude(pk=person.pk).first()
    other.photo.save("other.png", SimpleUploadedFile("other.png", picture("PNG", size=(300, 300)), content_type="image/png"), save=True)
    mine = [disk_path(thumbs.thumbnail(person.photo, size).url) for size in (96, 192, 384)]
    theirs = disk_path(thumbs.thumbnail(other.photo, 96).url)
    assert all(path.exists() for path in mine) and theirs.exists()
    sealed_before = len(list(sealed_root().glob("*.webp")))
    with django_capture_on_commit_callbacks(execute=True):
        personal_data.anonymise_person(teacher, "A request from the person", officer)
    assert not any(path.exists() for path in mine)  # out of the public folder: nobody can reach them by their address
    assert len(list(sealed_root().glob("*.webp"))) == sealed_before + 3  # moved into the sealed folder, not deleted
    assert theirs.exists()  # someone else's thumbnail stays
    person.refresh_from_db()
    assert not person.photo and thumbs.thumbnail(person.photo, 96) == thumbs.Thumb("", False)


def test_a_teacher_without_a_photo_is_anonymised_without_error(demo_people, officer, django_capture_on_commit_callbacks):
    from core import personal_data

    with django_capture_on_commit_callbacks(execute=True):
        personal_data.anonymise_person(demo_people["faculty@fcb.example"], "A request from the person", officer)
