"""The photo gallery slots: the "Home page gallery" slot (an ordered list, up to 24 photos) and the gallery block of any page body.

Every photo has required alt text and an optional caption. The thumbnails are WebP renditions, the viewer is a native dialog with a keyboard and a phone in mind,
and with no JavaScript the gallery is a plain grid of links to the full pictures.
"""
import re
import uuid

import pytest
from django.core.exceptions import ValidationError

from modules.website.blocks import GalleryBlock
from modules.website.media_models import GalleryItem
from modules.website.models import BrandSettings

from .media_files import gallery_block, make_page
from .test_brand_settings import brand_audit, edit_url, form_data


def get(client, path="/"):
    return client.get(path, secure=False)


def home(client):
    return get(client).content.decode()


def section(page):
    found = re.search(r'<section class="section media-section photo-gallery-section".*?</div>\s*</section>', page, re.S)
    return found.group(0) if found else ""


def gallery_of(page):
    found = re.search(r'<section class="photo-gallery".*?</section>', page, re.S)
    return found.group(0) if found else ""


# --- the rules ---------------------------------------------------------------------------------------------------------------

def test_every_gallery_photo_needs_alt_text_and_a_caption_is_optional(brand_row, picture):
    item = GalleryItem(brand=brand_row, image=picture("One"), alt="", caption="")
    with pytest.raises(ValidationError) as caught:
        item.full_clean(exclude=["brand"])
    assert "alt" in caught.value.message_dict and "caption" not in caught.value.message_dict
    GalleryItem(brand=brand_row, image=picture("Two"), alt="A lecture", caption="").full_clean(exclude=["brand"])


def test_a_gallery_block_photo_needs_alt_text_and_a_gallery_holds_at_most_24(picture):
    block = GalleryBlock()
    one = picture("One")

    def value_of(photos):
        items = [{"type": "item", "id": str(uuid.uuid4()), "value": {"image": one.pk, "alt": alt, "caption": ""}} for alt in photos]
        return block.to_python({"title": "", "photos": items})

    block.clean(value_of(["A lecture"]))  # one photo with alt text is fine
    with pytest.raises(ValidationError):
        block.clean(value_of([""]))  # no alt text
    block.clean(value_of([f"Photo {n}" for n in range(24)]))
    with pytest.raises(ValidationError):
        block.clean(value_of([f"Photo {n}" for n in range(25)]))  # more than 24
    with pytest.raises(ValidationError):
        block.clean(value_of([]))  # and at least one photo


def test_the_settings_page_refuses_a_gallery_photo_without_alt_text_and_more_than_24(client, site, editor, picture):
    client.force_login(editor)
    one = picture("One")
    data = form_data(**{"gallery_items-TOTAL_FORMS": "1", "gallery_items-0-image": one.pk, "gallery_items-0-alt": "", "gallery_items-0-caption": "",
                        "gallery_items-0-ORDER": "1", "gallery_items-0-DELETE": ""})
    refused = client.post(edit_url(site), data)
    assert refused.status_code == 200 and not GalleryItem.objects.exists()
    many = {"gallery_items-TOTAL_FORMS": "25"}
    for n in range(25):
        many.update({f"gallery_items-{n}-image": one.pk, f"gallery_items-{n}-alt": f"Photo {n}", f"gallery_items-{n}-caption": "",
                     f"gallery_items-{n}-ORDER": str(n + 1), f"gallery_items-{n}-DELETE": ""})
    assert client.post(edit_url(site), form_data(**many)).status_code == 200 and not GalleryItem.objects.exists()


def test_an_editor_saves_a_gallery_in_the_order_given_and_the_audit_row_lists_the_photos(client, site, editor, picture):
    client.force_login(editor)
    first, second = picture("First"), picture("Second")
    data = form_data(**{"gallery_items-TOTAL_FORMS": "2",
                        "gallery_items-0-image": first.pk, "gallery_items-0-alt": "The first photo", "gallery_items-0-caption": "One", "gallery_items-0-ORDER": "2",
                        "gallery_items-0-DELETE": "",
                        "gallery_items-1-image": second.pk, "gallery_items-1-alt": "The second photo", "gallery_items-1-caption": "", "gallery_items-1-ORDER": "1",
                        "gallery_items-1-DELETE": ""})
    assert client.post(edit_url(site), data).status_code == 302
    assert [item.alt for item in BrandSettings.objects.get(site=site).gallery_items.order_by("sort_order")] == ["The second photo", "The first photo"]
    row = brand_audit().latest("id")
    assert row.changes["after"]["gallery"] == [[second.pk, "The second photo", ""], [first.pk, "The first photo", "One"]] and row.changes["before"]["gallery"] == []


# --- the home page slot: empty ---------------------------------------------------------------------------------------------

def test_visitors_see_nothing_when_the_gallery_slot_is_empty(client, site, brand_row):
    page = home(client)
    assert "photo-gallery" not in page and "Photo gallery: a set of photos" not in page and "data-lightbox" not in page


@pytest.mark.parametrize("who", ["website_editor", "super_admin"])
def test_editors_see_a_placeholder_that_says_what_belongs_there_and_the_size(client, site, brand_row, make_user, who):
    client.force_login(make_user(f"{who}@test.example", who))
    note = home(client)
    assert "Photo gallery: a set of photos goes here" in note and "up to 24 photos" in note and "1200 pixels wide" in note and "alt text" in note.lower()
    assert "#tab-video_and_gallery" in note and "data-lightbox" not in note


@pytest.mark.parametrize("who", ["office_staff", "faculty", "student", "dean"])
def test_other_signed_in_people_see_nothing_in_the_empty_slot(client, site, brand_row, make_user, who):
    client.force_login(make_user(f"{who}@test.example", who))
    assert "Photo gallery: a set of photos" not in home(client)


# --- the home page slot: filled ------------------------------------------------------------------------------------------------

def test_the_photos_show_in_the_order_the_office_chose_with_alt_text_captions_and_sizes(client, site, filled):
    grid = gallery_of(home(client))
    alts = re.findall(r'<img src="[^"]+" width="\d+" height="\d+" alt="([^"]*)" loading="lazy" decoding="async">', grid)
    assert alts == ["Photo 1 alt", "Photo 2 alt", "Photo 3 alt"]
    assert re.findall(r'class="photo-gallery__caption small">([^<]*)<', grid) == ["Caption 1", "Caption 2", "Caption 3"]
    assert 'class="photo-gallery__grid" role="list"' in grid


def test_the_order_follows_the_sort_order_not_the_row_number(client, site, filled):
    first = filled.gallery_items.get(alt="Photo 1 alt")
    first.sort_order = 9
    first.save()
    assert re.findall(r'alt="(Photo \d alt)"', gallery_of(home(client))) == ["Photo 2 alt", "Photo 3 alt", "Photo 1 alt"]


def test_thumbnails_and_large_pictures_are_different_webp_renditions(client, site, filled):
    grid = gallery_of(home(client))
    thumbs = re.findall(r'<img src="(/media/images/photo\d[^"]*)"', grid)
    larges = re.findall(r'class="photo-gallery__link" href="(/media/images/photo\d[^"]*)"', grid)
    assert len(thumbs) == len(larges) == 3
    assert all(t.endswith(".webp") and "fill-480x320" in t for t in thumbs) and all(l.endswith(".webp") and "max-1600x1600" in l for l in larges)
    assert not set(thumbs) & set(larges)


def test_the_gallery_heading_is_the_offices_or_a_default(client, site, filled):
    assert "Life in the department" in section(home(client))
    filled.home_gallery_heading = ""
    filled.save()
    assert "The department in pictures" in section(home(client))


def test_the_viewer_is_a_dialog_with_named_buttons_and_a_polite_live_region(client, site, filled):
    grid = gallery_of(home(client))
    assert '<dialog class="lightbox theme-light" data-lightbox aria-label="Photo viewer">' in grid
    for name in ("Close the photo viewer", "Previous photo", "Next photo"):
        assert re.search(rf'<button class="[^"]*" type="button" data-lightbox-[a-z]+ aria-label="{name}">', grid), name
    assert 'class="lightbox__info" aria-live="polite" aria-atomic="true"' in grid and "data-lightbox-count" in grid and "data-lightbox-caption" in grid
    assert "data-lightbox-alt" in grid  # the photo's description is read out too


def test_without_javascript_the_gallery_is_a_grid_of_links_to_the_full_pictures(client, site, filled):
    page = home(client)
    grid = gallery_of(page)
    assert len(re.findall(r'<a class="photo-gallery__link" href="/media/images/[^"]+\.webp"', grid)) == 3  # every thumbnail is a link to the big picture
    assert "<script" not in grid and not re.search(r"\son[a-z]+\s*=", grid) and "javascript:" not in grid  # nothing inline, so the policy lets it be
    assert re.search(r'<script src="/static/website/media\.js" defer></script>', page) and 'href="/static/website/media.css"' in page


def test_the_script_and_styles_only_enhance_the_grid():
    from pathlib import Path

    from django.conf import settings

    script = (Path(settings.BASE_DIR) / "modules" / "website" / "static" / "website" / "media.js").read_text(encoding="utf-8")
    # Escape closes a modal dialog by itself; the script answers the arrows, Tab, a swipe, Space, and gives focus back to the thumbnail
    for needle in ("showModal", "ArrowLeft", "ArrowRight", '"Tab"', "touchstart", "touchend", "opener.focus()", "typeof dialog.showModal", '"close"'):
        assert needle in script, needle
    assert "keydown" in script and '" "' in script  # Space as well as Enter (Enter is the link's own behaviour)
    assert not re.search(r"\bon(click|load|error)\s*=", script) and "eval(" not in script and "innerHTML" not in script


# --- no gallery can be broken ----------------------------------------------------------------------------------------------

def test_a_photo_whose_file_is_missing_is_left_out_and_the_page_still_renders(client, site, filled):
    gone = filled.gallery_items.get(alt="Photo 2 alt").image
    gone.file.storage.delete(gone.file.name)
    response = get(client)
    assert response.status_code == 200
    assert re.findall(r'alt="(Photo \d alt)"', gallery_of(response.content.decode())) == ["Photo 1 alt", "Photo 3 alt"]


def test_a_gallery_whose_photos_are_all_missing_counts_as_empty(client, site, filled, make_user):
    for item in filled.gallery_items.all():
        item.image.file.storage.delete(item.image.file.name)
    response = get(client)
    assert response.status_code == 200 and "photo-gallery" not in response.content.decode()
    client.force_login(make_user("e@test.example", "website_editor"))
    assert "Photo gallery: a set of photos goes here" in home(client)


def test_a_gallery_of_24_photos_renders_and_the_grid_never_asks_for_more(client, site, brand_row, picture):
    one = picture("One", 900, 600)
    for n in range(24):
        GalleryItem.objects.create(brand=brand_row, image=one, alt=f"Photo {n}", sort_order=n)
    assert len(re.findall(r'class="photo-gallery__item"', home(client))) == 24


# --- the gallery block in a page body --------------------------------------------------------------------------------------

def test_a_gallery_block_shows_its_title_photos_and_captions_on_any_page(client, site, picture):
    photos = [(picture(f"Block{n}", 1800, 1200), f"Block photo {n}", f"Caption {n}" if n % 2 else "") for n in range(1, 5)]
    page = make_page(site, [gallery_block("On campus", photos)])
    html = get(client, page.url).content.decode()
    grid = gallery_of(html)
    assert '<h2 class="photo-gallery__title as-h3">On campus</h2>' in grid and re.findall(r'alt="(Block photo \d)"', grid) == [f"Block photo {n}" for n in range(1, 5)]
    assert re.findall(r'class="photo-gallery__caption small">([^<]*)<', grid) == ["Caption 1", "Caption 3"] and "<dialog" in grid and 'loading="lazy"' in grid


def test_a_block_with_a_deleted_picture_leaves_that_photo_out(client, site, picture):
    keep, drop = picture("Keep", 1800, 1200), picture("Drop", 1800, 1200)
    page = make_page(site, [gallery_block("", [(keep, "Kept photo", ""), (drop, "Dropped photo", "")])])
    drop.delete()
    response = get(client, page.url)
    assert response.status_code == 200 and "Kept photo" in response.content.decode() and "Dropped photo" not in response.content.decode()


def test_a_block_with_no_usable_photo_renders_nothing_to_visitors_and_a_note_to_editors(client, site, picture, make_user):
    only = picture("Only", 1800, 1200)
    page = make_page(site, [gallery_block("", [(only, "The only photo", "")])])
    only.file.storage.delete(only.file.name)
    response = get(client, page.url)
    assert response.status_code == 200 and "photo-gallery" not in response.content.decode() and "slot-placeholder" not in response.content.decode()
    client.force_login(make_user("e@test.example", "website_editor"))
    assert "none of its pictures can be shown" in get(client, page.url).content.decode()


def test_the_gallery_slot_and_the_block_use_the_same_markup(client, site, filled):
    page = make_page(site, [gallery_block("", [(filled.gallery_items.first().image, "Same photo", "Same caption")])])
    assert 'class="photo-gallery"' in get(client, page.url).content.decode()  # one partial serves both
