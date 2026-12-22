"""The section banners: one named slot for every section of the public site, shown above the page heading, with a default for any other page.

A filled slot shows its picture (WebP, a srcset, a fixed shape, high priority). An empty slot shows nothing to visitors and a compact note to editors.
A section never borrows another section's picture, and the home page and the error pages have no banner.
"""
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.core.exceptions import ValidationError

from modules.website import banners
from modules.website.banner_models import banner_alt_field, banner_field
from modules.website.banners import BY_KEY, OTHER, SECTIONS, section_for_path
from modules.website.brand_services import Brand, load_row
from modules.website.models import AdmissionIndexPage, BrandSettings, EventIndexPage, JournalIndexPage

from .media_files import fill_media, make_page
from .test_brand_settings import brand_audit, edit_url, form_data

# a public address in each section, and what each belongs to
PATHS = {
    "/programmes/": "programmes", "/programmes/mba-ba/": "programmes", "/people/": "faculty", "/people/varun-hattangadi/": "faculty",
    "/admissions/": "admissions", "/admissions/mba-2026-28/": "admissions", "/research/": "research", "/research/phd/": "research",
    "/events/": "events", "/events/12th-aicc/": "events", "/notices/": "notices", "/notices/a-notice/": "notices", "/campus/": "campus",
    "/campus/halls/": "campus", "/placements/": "placements", "/timetable/": "timetable", "/student-life/": "student_life",
    "/grievance/": "grievance", "/grievance/track/": "grievance", "/verify/": "verify", "/verify/abc123/": "verify",
    "/about/": "about", "/contact/": "about", "/undergraduate-curriculum/": "about",
    "/search/": OTHER, "/privacy/": OTHER, "/security/": OTHER, "/a-new-page/": OTHER, "/programmesx/": OTHER, "/": OTHER, "": OTHER,
}
# pages that really exist in the test site, one per section: Django views, and Wagtail pages made below
VIEW_PATHS = {"programmes": "/programmes/", "faculty": "/people/", "notices": "/notices/", "campus": "/campus/", "placements": "/placements/",
              "timetable": "/timetable/", "student_life": "/student-life/", "grievance": "/grievance/", "verify": "/verify/", OTHER: "/search/"}


def get(client, path="/"):
    return client.get(path, secure=False)


def html(client, path):
    response = get(client, path)
    assert response.status_code == 200, path
    return response.content.decode()


@pytest.fixture
def wagtail_pages(site):
    """The Wagtail pages of four sections, at the addresses the real site uses."""
    root = site.root_page
    make_page(site, [], slug="about", title="About")
    root.add_child(instance=AdmissionIndexPage(title="Admissions", slug="admissions"))
    root.add_child(instance=EventIndexPage(title="Events", slug="events"))
    root.add_child(instance=JournalIndexPage(title="Research", slug="research"))
    return {"about": "/about/", "admissions": "/admissions/", "events": "/events/", "research": "/research/"}


def banner_tags(page):
    return re.findall(r'<figure class="section-banner">(<img [^>]*>)</figure>', page)


# --- the list of sections ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path, key", sorted(PATHS.items()))
def test_every_public_address_belongs_to_one_section(path, key):
    assert section_for_path(path).key == key


def test_every_section_is_reached_by_some_address_and_the_default_is_last():
    assert {section_for_path(path).key for path in PATHS} == {section.key for section in SECTIONS}
    assert SECTIONS[-1].key == OTHER and SECTIONS[-1].label == "Default for any other page" and len({s.key for s in SECTIONS}) == len(SECTIONS)
    assert len(SECTIONS) == 14 and all(section.where and section.label for section in SECTIONS)


def test_every_section_has_a_picture_slot_and_an_alt_text_slot(site):
    row = BrandSettings(site=site)
    for section in SECTIONS:
        assert hasattr(row, banner_field(section.key) + "_id") and hasattr(row, banner_alt_field(section.key))


def test_the_settings_page_names_every_section_slot(client, site, editor):
    client.force_login(editor)
    page = client.get(edit_url(site)).content.decode()
    assert 'id="tab-label-section_banners"' in page or "Section banners" in page
    for section in SECTIONS:
        assert f"{section.label} banner" in page, section.label
    assert page.count("1600 by 400 pixels") >= len(SECTIONS)
    assert "Only publish pictures of people who have agreed" in page


# --- what is refused ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("section", SECTIONS, ids=lambda s: s.key)
def test_a_banner_picture_without_alt_text_is_refused_for_every_section(brand_row, picture, section):
    setattr(brand_row, banner_field(section.key), picture("b", 1700, 500))
    with pytest.raises(ValidationError) as caught:
        brand_row.full_clean()
    assert "Alt text is required" in " ".join(caught.value.message_dict[banner_alt_field(section.key)])
    setattr(brand_row, banner_alt_field(section.key), "A picture of the lawn")
    brand_row.full_clean()


def test_the_settings_page_refuses_a_banner_without_alt_text_and_saves_one_with_it(client, site, editor, picture):
    client.force_login(editor)
    chosen = picture("Events banner", 1700, 500).pk
    refused = client.post(edit_url(site), form_data(banner_events=chosen))
    assert refused.status_code == 200 and b"Alt text is required" in refused.content
    assert not BrandSettings.objects.filter(site=site).exclude(banner_events=None).exists()
    saved = client.post(edit_url(site), form_data(banner_events=chosen, banner_events_alt="Students at the conference"))
    assert saved.status_code == 302 and BrandSettings.objects.get(site=site).banner_events_id == chosen


@pytest.mark.parametrize("held", [("office_staff",), ("faculty",), ("student",), ("dean",)])
def test_other_roles_cannot_change_a_banner(client, site, make_user, picture, held):
    client.force_login(make_user("other@test.example", *held))
    saved = client.post(edit_url(site), form_data(banner_events=picture("b", 1700, 500).pk, banner_events_alt="Not allowed"))
    assert saved.status_code == 403 and not BrandSettings.objects.exclude(banner_events=None).exists()


def test_a_change_to_a_banner_is_audited_with_before_and_after(brand_row, picture):
    chosen = picture("Notices banner", 1700, 500)
    brand_row.banner_notices, brand_row.banner_notices_alt = chosen, "The notice board"
    brand_row.save()
    row = brand_audit().latest("id")
    assert row.action == "update" and "banner_notices_id" in row.summary and "banner_notices_alt" in row.summary
    assert row.changes["before"] == {"banner_notices_alt": "", "banner_notices_id": None} and row.changes["after"] == {"banner_notices_alt": "The notice board",
                                                                                                                        "banner_notices_id": chosen.pk}
    brand_row.save()
    assert brand_audit().latest("id").pk == row.pk  # saving with no change wrote nothing


# --- filled slots ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("key, path", sorted(VIEW_PATHS.items()))
def test_a_filled_slot_shows_its_picture_above_the_heading_on_the_pages_of_that_section(client, site, filled, key, path):
    page = html(client, path)
    tags = banner_tags(page)
    assert len(tags) == 1
    tag = tags[0]
    assert re.search(rf'src="/media/images/banner_{key}[^"]*fill-1600x400[^"]*\.webp"', tag)
    assert re.search(rf'srcset="/media/images/banner_{key}[^" ]*fill-800x200[^" ]*\.webp 800w, /media/images/banner_{key}[^" ]*fill-1600x400[^" ]*\.webp 1600w"', tag)
    assert re.search(r'width="\d+" height="\d+"', tag) and f'alt="Picture for {BY_KEY[key].label}"' in tag
    assert 'fetchpriority="high"' in tag and 'loading="eager"' in tag and "lazy" not in tag  # the first thing on the page: not lazy
    main = page.split('<main id="main">')[1]
    assert main.index("section-banner") < main.index("<h1")


def test_the_wagtail_pages_of_each_section_show_their_banner_too(client, site, filled, wagtail_pages):
    for key, path in wagtail_pages.items():
        tags = banner_tags(html(client, path))
        assert len(tags) == 1 and f"banner_{key}" in tags[0], path


def test_a_section_never_borrows_another_sections_picture_or_the_default(client, site, brand_row, picture, wagtail_pages):
    brand_row.banner_other, brand_row.banner_other_alt = picture("only_default", 1700, 500), "The default"
    brand_row.save()
    assert banner_tags(html(client, "/programmes/")) == [] and banner_tags(html(client, "/events/")) == []  # their slots are empty
    assert len(banner_tags(html(client, "/search/"))) == 1 and "only_default" in banner_tags(html(client, "/search/"))[0]  # a page in no section uses the default


def test_the_home_page_and_the_error_pages_have_no_banner(client, site, filled, make_user):
    for who in (None, "website_editor"):
        if who:
            client.force_login(make_user("e@test.example", who))
        assert "section-banner" not in html(client, "/") and "Banner for" not in html(client, "/")
        for page in (get(client, "/no-such-page/"), client.get("/portal/", secure=False)):
            assert "section-banner" not in page.content.decode() and "Banner for" not in page.content.decode()
    assert get(client, "/no-such-page/").status_code == 404


def test_the_banner_has_a_fixed_shape_so_the_page_does_not_jump():
    css = (Path(settings.BASE_DIR) / "modules" / "website" / "static" / "website" / "media.css").read_text(encoding="utf-8")
    assert re.search(r"\.section-banner img \{[^}]*aspect-ratio: 4 / 1; object-fit: cover", css)
    assert re.search(r"@media \(max-width: 640px\) \{ \.section-banner img \{ aspect-ratio: 5 / 2; \} \}", css)
    assert banners.BANNER_SIZE == (1600, 400)


# --- empty slots ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/programmes/", "/people/", "/notices/", "/search/", "/verify/"])
def test_visitors_see_no_banner_and_no_note_when_the_slot_is_empty(client, site, brand_row, path):
    page = html(client, path)
    assert "section-banner" not in page and "Banner for" not in page and "slot-placeholder" not in page


@pytest.mark.parametrize("who", ["website_editor", "super_admin"])
@pytest.mark.parametrize("path, key", [("/programmes/", "programmes"), ("/people/", "faculty"), ("/campus/", "campus"), ("/verify/", "verify"), ("/search/", OTHER)])
def test_editors_see_a_compact_note_that_names_the_section_and_the_size(client, site, brand_row, make_user, who, path, key):
    client.force_login(make_user(f"{who}@test.example", who))
    page = html(client, path)
    note = re.search(r'<div class="wrap section-banner-wrap">\s*<div class="slot-placeholder slot-placeholder--compact" role="note">.*?tab Section banners</a>', page, re.S).group(0)
    assert f"Banner for {BY_KEY[key].label}: a wide picture goes here" in note and "1600 by 400 pixels" in note and "Alt text is required" in note
    assert "#tab-section_banners" in note and "tab Section banners" in note
    assert page.split('<main id="main">')[1].index("slot-placeholder") < page.split('<main id="main">')[1].index("<h1")


@pytest.mark.parametrize("who", ["office_staff", "faculty", "student", "dean"])
def test_other_signed_in_people_never_see_the_note(client, site, brand_row, make_user, who):
    client.force_login(make_user(f"{who}@test.example", who))
    assert "Banner for" not in html(client, "/programmes/")


def test_an_editor_sees_the_note_only_for_an_empty_slot(client, site, filled, make_user):
    filled.banner_events = None
    filled.save()
    client.force_login(make_user("e@test.example", "website_editor"))
    assert "Banner for" not in html(client, "/programmes/")  # filled
    BrandSettings.objects.filter(pk=filled.pk).update(banner_programmes=None)
    assert "Banner for Programmes" in html(client, "/programmes/")


# --- no banner can be broken --------------------------------------------------------------------------------------------------------

def test_a_banner_whose_file_is_missing_counts_as_empty(client, site, brand_row, picture, make_user):
    image = picture("lost", 1700, 500)
    brand_row.banner_programmes, brand_row.banner_programmes_alt = image, "A lost picture"
    brand_row.save()
    image.file.storage.delete(image.file.name)
    response = get(client, "/programmes/")
    assert response.status_code == 200 and "section-banner" not in response.content.decode()
    client.force_login(make_user("e@test.example", "website_editor"))
    assert "Banner for Programmes" in html(client, "/programmes/")


def test_a_deleted_banner_picture_empties_the_slot_and_keeps_the_text(client, site, brand_row, picture):
    image = picture("gone", 1700, 500)
    brand_row.banner_programmes, brand_row.banner_programmes_alt = image, "Gone"
    brand_row.save()
    image.delete()
    response = get(client, "/programmes/")
    assert response.status_code == 200 and "section-banner" not in response.content.decode()
    assert BrandSettings.objects.get(pk=brand_row.pk).banner_programmes_id is None


def test_a_picture_that_cannot_be_read_does_not_break_the_page(client, site, brand_row, picture):
    image = picture("damaged", 1700, 500)
    with image.file.open("wb") as handle:
        handle.write(b"this is not a picture")
    brand_row.banner_programmes, brand_row.banner_programmes_alt = image, "Damaged"
    brand_row.save()
    response = get(client, "/programmes/")
    assert response.status_code == 200 and "section-banner" not in response.content.decode()


def test_with_no_saved_row_every_page_still_renders_without_a_banner(client, site):
    assert not BrandSettings.objects.exists()
    assert "section-banner" not in html(client, "/programmes/") and not BrandSettings.objects.exists()  # reading never writes


# --- the "still on the default" list ---------------------------------------------------------------------------------------------------

def test_the_list_names_the_banners_the_office_has_not_filled(brand_row, picture):
    assert "section banners" in Brand(row=brand_row).media_unset()  # none set: one name
    fill_media(brand_row, picture, photos=1)
    assert Brand(row=load_row()).media_unset() == []
    BrandSettings.objects.filter(pk=brand_row.pk).update(banner_verify=None, banner_grievance=None)
    assert Brand(row=load_row()).media_unset() == ["raise a grievance banner", "check a certificate banner"]  # a few missing: named one by one
    BrandSettings.objects.filter(pk=brand_row.pk).update(banner_events=None, banner_notices=None, banner_campus=None)
    assert Brand(row=load_row()).media_unset() == ["5 of 14 section banners"]  # many missing: counted


def test_editors_see_the_banners_in_the_one_still_on_the_default_note(client, site, brand_row, make_user):
    client.force_login(make_user("e@test.example", "website_editor"))
    note = html(client, "/search/").split("Still on the default:")[1].split("</p>")[0]
    assert "home page video, home page gallery, section banners." in note
