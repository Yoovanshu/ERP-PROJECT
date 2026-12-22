"""Every brand slot shows the real asset when it is filled and a safe fallback (or an editor-only placeholder) when it is empty."""
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile

from modules.website.models import BrandSettings, PhotoStripItem


def get(client, path="/"):
    return client.get(path, secure=False)


def nonce_of(response):
    return re.search(r"'nonce-([^']+)'", response["Content-Security-Policy"]).group(1)


# --- logos, browser icon, social preview ---------------------------------------------------------------------------

def test_with_nothing_set_the_pages_show_the_shipped_defaults(client, site):
    page = get(client).content.decode()
    assert "brand__logo" not in page and "brand__mark" in page
    assert "ui/img/favicon.svg" in page and "apple-touch-icon" not in page
    assert 'property="og:image"' not in page and 'property="og:type"' in page
    assert "slot-placeholder" not in page and "photo-strip" not in page


def test_the_header_and_footer_logos_replace_the_mark_and_the_sign_in_logo_shows_on_sign_in(client, site, filled):
    page = get(client).content.decode()
    assert page.count('class="brand__logo"') >= 3  # header, mobile menu, footer
    assert "brand__mark" in page  # the small ribbon mark is not a slot
    assert re.search(r'class="brand__logo" src="/media/images/logo_header[^"/]*\.webp"', page)
    assert re.search(r'class="brand__logo" src="/media/images/logo_footer[^"/]*\.webp"', page)
    sign_in = get(client, "/accounts/login/").content.decode()
    assert re.search(r'class="brand__logo" src="/media/images/logo_signin[^"/]*\.webp"', sign_in)


def test_the_browser_icon_and_phone_icon_links_use_the_uploaded_picture(client, site, filled):
    page = get(client).content.decode()
    assert re.search(r'<link rel="icon" href="/media/images/favicon[^"/]*\.png" type="image/png" sizes="64x64">', page)
    assert re.search(r'<link rel="apple-touch-icon" href="/media/images/favicon[^"/]*\.png">', page)
    assert "ui/img/favicon.svg" not in page


def test_the_social_preview_is_a_full_address_in_the_share_tags_of_public_pages(client, site, filled):
    page = get(client).content.decode()
    found = re.search(r'<meta property="og:image" content="([^"]+)">', page)
    assert found and re.fullmatch(re.escape(settings.SITE_URL) + r"/media/images/social_preview[^/]*\.jpg", found.group(1))
    assert 'content="1200"' in page and 'content="630"' in page and 'name="twitter:card" content="summary_large_image"' in page


def test_a_logo_whose_file_is_missing_falls_back_instead_of_breaking_the_page(client, site, filled):
    filled.logo_header.file.storage.delete(filled.logo_header.file.name)  # the original is gone; no rendition exists yet
    response = get(client)
    page = response.content.decode()
    assert response.status_code == 200 and "logo_header" not in page and "logo_footer" in page  # only the unreadable slot falls back
    assert page.count('class="brand__logo"') >= 1 and "brand__mark" in page


# --- colours and fonts ---------------------------------------------------------------------------------------------

def test_no_colours_and_no_fonts_means_no_style_block(client, site):
    assert not re.search(r"<style nonce", get(client).content.decode())


def test_the_chosen_colours_become_a_style_block_that_carries_the_request_nonce(client, site, brand_row):
    brand_row.primary_light, brand_row.accent_light, brand_row.accent_dark = "#D81B72", "#B3105E", "#FF7DB8"
    brand_row.save()
    response = get(client)
    page = response.content.decode()
    block = re.search(r'<style nonce="([^"]+)">(.*?)</style>', page, re.S)
    assert block and block.group(1) == nonce_of(response)
    assert "--brand: #D81B72;" in block.group(2) and "--accent-ink: #B3105E;" in block.group(2) and '[data-theme="dark"]' in block.group(2)
    assert "unsafe-inline" not in response["Content-Security-Policy"].split("script-src")[1].split(";")[0]  # scripts stay nonce only


def test_the_nonce_is_different_on_each_request(client, site, brand_row):
    brand_row.accent_light = "#B3105E"
    brand_row.save()
    first, second = (re.search(r'<style nonce="([^"]+)"', get(client).content.decode()).group(1) for _ in range(2))
    assert first != second


def test_an_uploaded_font_is_served_from_our_own_media_and_the_shipped_font_is_the_fallback(client, site, brand_row):
    brand_row.heading_font = SimpleUploadedFile("Heading.woff2", b"wOF2" + b"\0" * 64)
    brand_row.save()
    page = get(client).content.decode()
    css = re.search(r'<style nonce="[^"]+">(.*?)</style>', page, re.S).group(1)
    assert re.search(r'src: url\("/media/brand/fonts/Heading[^"]*\.woff2"\) format\("woff2"\)', css)
    assert '--font-display: "Brand heading", "Bricolage"' in css
    assert "http" not in css and "fonts.googleapis" not in page
    assert "bricolage-grotesque.woff2" not in page  # the shipped heading font is no longer preloaded
    assert 'href="/static/ui/fonts/instrument-sans.woff2"' in page  # the body font is still the shipped one


def test_the_shipped_fonts_exist_as_the_fallback():
    folder = Path(settings.BASE_DIR) / "ui" / "static" / "ui" / "fonts"
    assert {"bricolage-grotesque.woff2", "instrument-sans.woff2"} <= {p.name for p in folder.iterdir()}


def test_the_primary_button_uses_the_brand_tokens_and_no_raw_colour():
    css = (Path(settings.BASE_DIR) / "ui" / "static" / "ui" / "css" / "components.css").read_text(encoding="utf-8")
    line = next(row for row in css.splitlines() if row.startswith(".btn--primary {"))
    assert "var(--brand)" in line and "var(--brand-fg)" in line and "#" not in line


# --- the home page pictures and who sees a placeholder -------------------------------------------------------------

def test_visitors_see_neither_a_placeholder_nor_an_empty_section_when_the_picture_slots_are_empty(client, site, brand_row):
    page = get(client).content.decode()
    assert "slot-placeholder" not in page and "brand-hero" not in page and "strip-section" not in page


@pytest.mark.parametrize("who", ["website_editor", "super_admin"])
def test_editors_see_a_placeholder_that_says_what_belongs_there_and_the_size(client, site, brand_row, make_user, who):
    client.force_login(make_user(f"{who}@test.example", who))
    page = get(client).content.decode()
    # the compact note in the opening; the strip, the video and the gallery each have a full note (the video and gallery are tested in test_media_slots.py)
    assert page.count('class="slot-placeholder slot-placeholder--compact"') == 1 and page.count('class="slot-placeholder"') == 3
    assert "Hero picture" in page and "1600 by 700 pixels" in page
    assert "Photo strip" in page and "480 by 320 pixels" in page and "alt text" in page.lower()
    assert "Settings, Brand and media" in page and "/cms/settings/website/brandsettings/" in page


@pytest.mark.parametrize("who", ["office_staff", "faculty", "student", "dean"])
def test_other_signed_in_people_never_see_the_placeholder(client, site, brand_row, make_user, who):
    client.force_login(make_user(f"{who}@test.example", who))
    assert "slot-placeholder" not in get(client).content.decode()


def test_the_hero_picture_has_alt_text_dimensions_a_srcset_and_loads_at_once_with_high_priority(client, site, filled):
    page = get(client).content.decode()
    tag = re.search(r'<div class="hero__picture"[^>]*>\s*<img ([^>]+)>', page).group(1)
    assert 'alt="Students on the lawn"' in tag and 'fetchpriority="high"' in tag and 'decoding="async"' in tag
    assert 'loading="lazy"' not in tag and 'loading="eager"' in tag
    assert re.search(r'width="1600" height="700"', tag) and "800w" in tag and "1600w" in tag and ".webp" in tag


def test_the_strip_shows_the_photos_in_the_order_the_office_chose_each_with_its_alt_text(client, site, brand_row, picture):
    for order, label in enumerate(["Third", "First", "Second"]):
        PhotoStripItem.objects.create(brand=brand_row, image=picture(label), alt=f"Alt {label}", sort_order=[2, 0, 1][order])
    page = get(client).content.decode()
    shown = re.findall(r'<li><img src="[^"]+" width="480" height="320" alt="(Alt [A-Za-z]+)" loading="lazy" decoding="async"></li>', page)
    assert shown == ["Alt First", "Alt Second", "Alt Third"]
    assert 'class="photo-strip"' in page and "--n: 3" in page


def test_the_strip_is_repeated_for_the_loop_but_only_one_set_is_read_aloud(client, site, brand_row, picture):
    PhotoStripItem.objects.create(brand=brand_row, image=picture("One"), alt="Alt One", sort_order=0)
    page = get(client).content.decode()
    items = re.findall(r"<li( aria-hidden=\"true\")?><img [^>]*alt=\"Alt One\"", page)
    assert len(items) >= 16 and items.count("") == 1  # eight repeats in each of two copies; exactly one is not hidden


def test_switching_the_strip_off_hides_it_from_everyone_including_editors(client, site, brand_row, picture, make_user):
    PhotoStripItem.objects.create(brand=brand_row, image=picture("One"), alt="Alt One", sort_order=0)
    brand_row.strip_enabled = False
    brand_row.save()
    assert "photo-strip" not in get(client).content.decode()
    client.force_login(make_user("e@test.example", "website_editor"))
    page = get(client).content.decode()
    assert "photo-strip" not in page and "Photo strip: a row" not in page
    assert PhotoStripItem.objects.filter(brand=brand_row).count() == 1  # the photos are kept


def test_the_strip_stops_moving_for_reduced_motion_both_in_the_media_query_and_in_the_no_motion_class():
    css = (Path(settings.BASE_DIR) / "modules" / "website" / "static" / "website" / "brand.css").read_text(encoding="utf-8")
    query = css.split("@media (prefers-reduced-motion: reduce)")[1].split("\n}\n")[0]
    assert "animation: none" in query and 'li[aria-hidden="true"] { display: none; }' in query
    assert ".no-motion .photo-strip__track { animation: none;" in css
    assert ".photo-strip__track { display: flex; gap: 12px; width: max-content; margin: 0; padding: 0; list-style: none; animation: strip-run" in css


def test_the_brand_stylesheet_uses_tokens_and_no_colour_values():
    css = (Path(settings.BASE_DIR) / "modules" / "website" / "static" / "website" / "brand.css").read_text(encoding="utf-8")
    without_masks = re.sub(r"mask-image:[^;]+;", "", css)  # the fade at the edge of the strip uses an alpha mask, as the faculty marquee does
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", without_masks)


def test_only_the_default_site_is_read_and_reading_never_writes_a_row(client, site):
    get(client)
    assert not BrandSettings.objects.exists()
