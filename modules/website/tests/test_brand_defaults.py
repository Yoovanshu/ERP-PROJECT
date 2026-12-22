"""The hero picture inside the opening scene, and the editor-only notes for slots that are still on their shipped default."""
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.template import Context, Template

from modules.website.brand_services import Brand, load_row

from .media_files import fill_media

NOTE = 'class="brand-note"'
LIST = "Still on the default:"
EDIT = "/cms/settings/website/brandsettings/"


def get(client, path="/"):
    return client.get(path, secure=False)


def hero_section(page):
    return re.search(r'<section class="hero".*?</section>', page, re.S).group(0)


def set_everything(row, picture):
    """Fill every slot in the list: all pictures, one colour of each pair, both fonts, the home page video and gallery and every banner."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    for slot in ("logo_header", "logo_footer", "logo_signin", "favicon", "logo_letterhead", "logo_email", "social_preview"):
        setattr(row, slot, picture(slot))
    row.primary_light, row.accent_light = "#D81B72", "#B3105E"
    row.heading_font = SimpleUploadedFile("Heading.woff2", b"wOF2" + b"\0" * 64)
    row.body_font = SimpleUploadedFile("Body.woff2", b"wOF2" + b"\0" * 64)
    row.save()
    fill_media(row, picture)


# --- the hero picture is the backdrop of the opening scene -------------------------------------------------------------

def test_the_hero_picture_sits_inside_the_opening_scene_and_there_is_no_separate_section(client, site, filled):
    page = get(client).content.decode()
    hero = hero_section(page)
    stage = hero.index('class="hero__stage"')
    assert 'class="hero__picture"' in hero and stage < hero.index('class="hero__picture"') < hero.index('class="hero__copy')  # behind the headline in the stage
    assert 'class="hero__picture" data-range="0 0.7"' in hero  # the mosaic's own range, so it moves the same way
    assert "brand-hero" not in page and page.count('class="hero__picture"') == 1
    assert 'alt="Students on the lawn"' in hero and 'fetchpriority="high"' in hero


def test_with_a_hero_picture_the_picture_takes_the_place_of_the_mosaic(client, site, filled):
    hero = hero_section(get(client).content.decode())
    assert "hero__mosaic" not in hero and "hero__board" in hero  # the live board card stays


def test_without_a_hero_picture_the_mosaic_shows_as_before(client, site, brand_row):
    hero = hero_section(get(client).content.decode())
    assert "hero__mosaic" in hero and "hero__picture" not in hero and "<img" not in hero.split("hero__board")[0]


def test_the_hero_picture_moves_with_the_scroll_like_the_mosaic_and_uses_tokens_only():
    css = (Path(settings.BASE_DIR) / "modules" / "website" / "static" / "website" / "home.css").read_text(encoding="utf-8")
    assert re.search(r"\.js-motion \.hero__picture \{[^}]*var\(--t, 0\)", css)  # the same scroll variable the mosaic reads, under the same switch
    block = "".join(re.findall(r"\.hero__picture[^{]*\{[^}]*\}", css))
    assert "color-mix(in srgb, var(--paper)" in block and "var(--glass-rgb)" in block
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|hsla?\(", block) and "rgba(var(--glass-rgb)" in block and not re.search(r"rgba\(\d", block)


def test_an_editor_without_a_hero_picture_sees_a_compact_note_inside_the_opening_not_a_section(client, site, brand_row, make_user):
    client.force_login(make_user("e@test.example", "website_editor"))
    hero = hero_section(get(client).content.decode())
    note = hero.split('class="hero__note"')[1]
    assert "slot-placeholder--compact" in note and "Hero picture" in note and EDIT in note
    assert hero.index("hero__actions") < hero.index("hero__note") < hero.index("hero__board")  # after the buttons, so nothing is covered
    assert "Only website editors" not in note.split("</section>")[0].split("hero__board")[0]  # the compact form leaves out the long sentence


def test_a_visitor_and_other_signed_in_people_never_get_the_hero_note(client, site, brand_row, make_user):
    assert "hero__note" not in get(client).content.decode()
    client.force_login(make_user("s@test.example", "student"))
    assert "hero__note" not in get(client).content.decode()


# --- defaults_in_use ---------------------------------------------------------------------------------------------------

def test_with_nothing_set_every_slot_that_is_on_its_default_or_empty_is_listed_in_a_fixed_order(brand_row):
    assert Brand(row=brand_row).defaults_in_use == ["header logo", "footer logo", "sign-in logo", "browser icon", "letterhead logo", "email logo",
                                                    "social preview", "colours", "fonts", "home page video", "home page gallery", "section banners"]
    assert Brand(row=brand_row).defaults_unseen == ["browser icon", "letterhead logo", "email logo", "social preview", "colours", "fonts",
                                                    "home page video", "home page gallery", "section banners"]


def test_a_filled_slot_leaves_the_list(brand_row, picture):
    brand_row.logo_footer, brand_row.favicon = picture("f"), picture("i")
    brand_row.save()
    names = Brand(row=load_row()).defaults_in_use
    assert "footer logo" not in names and "browser icon" not in names and "header logo" in names and "email logo" in names


def test_colours_and_fonts_are_named_one_by_one_once_one_of_a_pair_is_set(brand_row):
    from django.core.files.uploadedfile import SimpleUploadedFile

    brand_row.accent_dark = "#FF7DB8"
    brand_row.heading_font = SimpleUploadedFile("Heading.woff2", b"wOF2" + b"\0" * 64)
    brand_row.save()
    names = Brand(row=load_row()).defaults_in_use
    assert "colours" not in names and "primary colour" in names and "accent colour" not in names
    assert "fonts" not in names and "body font" in names and "heading font" not in names


def test_everything_set_gives_an_empty_list(brand_row, picture):
    set_everything(brand_row, picture)
    brand = Brand(row=load_row())
    assert brand.defaults_in_use == [] and brand.defaults_unseen == []


def test_a_picture_whose_file_is_missing_counts_as_still_on_the_default(brand_row, picture):
    brand_row.logo_email = picture("gone")
    brand_row.save()
    assert "email logo" not in Brand(row=load_row()).defaults_in_use
    brand_row.logo_email.file.storage.delete(brand_row.logo_email.file.name)
    assert "email logo" in Brand(row=load_row()).defaults_in_use


def test_the_list_costs_no_query_of_its_own_once_the_row_is_loaded(brand_row, django_assert_num_queries):
    brand = Brand(row=load_row())
    with django_assert_num_queries(0):
        assert brand.defaults_in_use and brand.defaults_unseen


# --- the editor-only notes ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("who", ["website_editor", "super_admin"])
def test_editors_see_the_default_logo_notes_and_the_list_of_what_is_still_on_the_default(client, site, brand_row, make_user, who):
    client.force_login(make_user(f"{who}@test.example", who))
    page = get(client).content.decode()
    assert page.count(NOTE) == 2 and page.count("brand--default") == 2  # header and footer (the mobile menu and the portal sidebar have none)
    assert page.count(f'role="note"><a href="{EDIT}{site.pk}/">Default logo<span class="brand-note__more">. Replace it in Brand and media</span></a>') == 2
    assert LIST in page and "browser icon, letterhead logo, email logo, social preview, colours, fonts, home page video, home page gallery, section banners." in page
    assert 'class="defaults-note" role="note"' in page and f'href="{EDIT}{site.pk}/">Replace them in Settings, Brand and media' in page
    assert "sign-in logo" not in page.split(LIST)[1].split("</p>")[0]  # logos with a visible mark are not in the list: they have their own note


def test_the_note_is_next_to_the_logo_link_never_inside_it(client, site, brand_row, make_user):
    client.force_login(make_user("e@test.example", "website_editor"))
    page = get(client).content.decode()
    before_note = page.split('<span class="brand-slot">')[1].split(NOTE)[0]
    assert before_note.count("<a ") == 1 and before_note.count("</a>") == 1  # the logo link is closed before the note begins
    assert "defaults-note" in page.split("</main>")[1].split("<footer")[0]  # above the footer


@pytest.mark.parametrize("who", ["office_staff", "faculty", "student", "dean"])
def test_visitors_and_other_signed_in_people_never_see_a_default_note(client, site, brand_row, make_user, who):
    for page in (get(client).content.decode(), get(client, "/accounts/login/").content.decode()):
        assert NOTE not in page and "brand--default" not in page and LIST not in page and "defaults-note" not in page
    client.force_login(make_user(f"{who}@test.example", who))
    page = get(client).content.decode()
    assert NOTE not in page and LIST not in page and "defaults-note" not in page


def test_a_default_logo_note_goes_only_where_the_slot_is_still_on_the_default(client, site, brand_row, picture, make_user):
    brand_row.logo_header = picture("h")
    brand_row.save()
    client.force_login(make_user("e@test.example", "website_editor"))
    page = get(client).content.decode()
    assert page.count(NOTE) == 1 and page.count("brand--default") == 1  # only the footer logo is still the default
    assert re.search(r'class="brand__logo" src="/media/images/h[^"]*\.webp"', page)


def test_the_list_disappears_and_so_do_the_logo_notes_when_every_slot_is_set(client, site, brand_row, picture, make_user):
    set_everything(brand_row, picture)
    client.force_login(make_user("e@test.example", "website_editor"))
    page = get(client).content.decode()
    assert LIST not in page and "defaults-note" not in page and NOTE not in page and "brand--default" not in page


def test_the_list_only_names_what_is_left(client, site, brand_row, picture, make_user):
    brand_row.favicon, brand_row.social_preview = picture("i"), picture("s", 1700, 1000)
    brand_row.save()
    client.force_login(make_user("e@test.example", "website_editor"))
    listed = get(client).content.decode().split(LIST)[1].split("</p>")[0]
    assert "browser icon" not in listed and "social preview" not in listed and "letterhead logo, email logo, colours, fonts, home page video, home page gallery, section banners." in listed


def test_the_sign_in_logo_note_shows_to_an_editor_and_not_to_a_visitor(site, brand_row, make_user):
    editor = make_user("e@test.example", "website_editor")
    template = Template('{% include "ui/components/brand.html" with slot="signin" note=True %}')
    mine = template.render(Context({"brand": Brand(row=brand_row, user=editor)}))
    theirs = template.render(Context({"brand": Brand(row=brand_row, user=None)}))
    assert 'role="note"' in mine and "Default logo" in mine and "brand--default" in mine
    assert "Default logo" not in theirs and "brand--default" not in theirs and 'class="brand-slot"' not in theirs


def test_the_portal_sidebar_and_mobile_menu_logos_have_no_note(site, brand_row, make_user):
    template = Template('{% include "ui/components/brand.html" with compact=True %}')
    html = template.render(Context({"brand": Brand(row=brand_row, user=make_user("e@test.example", "website_editor"))}))
    assert "Default logo" not in html and "brand-slot" not in html


def test_the_note_styles_use_tokens_and_no_raw_colour():
    css = (Path(settings.BASE_DIR) / "ui" / "static" / "ui" / "css" / "components.css").read_text(encoding="utf-8")
    block = css[css.index(".brand-slot {"):css.index("/* ---------- Charts")]
    assert ".defaults-note {" in block and not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", block)
