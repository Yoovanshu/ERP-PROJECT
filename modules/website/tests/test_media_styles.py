"""The media styles and script: tokens only (so light and dark both work), big tap targets, a layout that holds at 390 px, and motion that can be switched off.

The by-eye proof (screenshots at 1440 and 390 px wide, light and dark, as a visitor and as an editor) is in the report of the work; these tests keep the rules that
make it true.
"""
import re
from pathlib import Path

import pytest
from django.conf import settings

BASE = Path(settings.BASE_DIR)
CSS = (BASE / "modules" / "website" / "static" / "website" / "media.css").read_text(encoding="utf-8")
BASE_CSS = (BASE / "ui" / "static" / "ui" / "css" / "base.css").read_text(encoding="utf-8")
RULES = re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", CSS, flags=re.S))


def rule(selector):
    """The declarations of the first rule whose selector is exactly `selector`."""
    for found, body in RULES:
        if found.strip() == selector:
            return body
    raise AssertionError(f"no rule for {selector}")


def test_the_stylesheet_uses_tokens_and_no_colour_values():
    without_comments = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|hsla?\(", without_comments)
    assert not re.search(r"\brgba?\((?!var\(--[a-z-]+-rgb\))", without_comments)  # rgba(var(--shadow-rgb), .9) is the token form; rgba(1, 2, 3, .5) is not
    assert not re.search(r"\b(white|black|red|green|blue|gray|grey|silver|navy)\b", without_comments, re.I)


def test_every_token_it_reads_is_declared_in_base_css():
    declared = set(re.findall(r"(--[a-z0-9-]+):", BASE_CSS))
    used = set(re.findall(r"var\((--[a-z0-9-]+)", CSS))
    assert used and not used - declared, used - declared


def test_the_viewer_is_dark_in_both_themes_because_it_carries_the_light_tokens():
    template = (BASE / "modules" / "website" / "templates" / "website" / "partials" / "gallery.html").read_text(encoding="utf-8")
    assert 'class="lightbox theme-light"' in template  # base.css re-declares the light tokens inside .theme-light, so --shadow-rgb is dark and --on-ink is white
    assert "background: rgba(var(--shadow-rgb)" in rule("dialog.lightbox") and "color: var(--on-ink)" in rule("dialog.lightbox")
    assert "background: transparent" in rule("dialog.lightbox::backdrop")  # custom properties are not reliably inherited by ::backdrop, so it is not used


def test_every_viewer_button_is_at_least_44_pixels_square_and_shows_a_focus_ring():
    body = rule(".lightbox__button")
    assert re.search(r"width: (4[4-9]|[5-9]\d)px; height: (4[4-9]|[5-9]\d)px", body)
    assert "outline" in rule(".lightbox__button:focus-visible")
    assert "outline" in rule(".photo-gallery__link:focus-visible") and "outline" in rule(".video-embed__play:focus-visible")


def test_pinch_zoom_is_not_blocked_and_a_sideways_swipe_reaches_the_script():
    assert "touch-action: pan-y pinch-zoom" in rule(".lightbox__stage")
    assert "touch-action: none" not in CSS and "user-scalable" not in CSS


def test_the_viewer_fills_the_screen_and_respects_the_safe_areas_of_a_phone():
    body = rule("dialog.lightbox")
    assert "inset: 0" in body and "100dvh" in body and "max-width: none" in body and "overflow: hidden" in body
    assert "env(safe-area-inset" in CSS


def test_motion_stops_under_reduced_motion_and_the_no_motion_class():
    assert "@media (prefers-reduced-motion: reduce)" in CSS
    assert "html:not(.no-motion) dialog.lightbox[open]" in CSS  # the fade runs only when motion is allowed
    assert ".no-motion .photo-gallery__link img" in CSS and ".no-motion .video-embed__button" in CSS
    assert re.search(r"@media \(prefers-reduced-motion: reduce\) \{ dialog\.lightbox\[open\] \{ animation: none; \} \}", CSS)


def test_the_grid_gives_two_columns_at_390_pixels_and_never_scrolls_sideways():
    body = rule(".photo-gallery__grid")
    minimum = int(re.search(r"minmax\(min\(100%, (\d+)px\), 1fr\)", body).group(1))
    content = 390 - 2 * 16  # the page gutter on a phone
    assert 2 * minimum + 12 <= content  # two columns of at least the minimum, with the 12 px gap
    assert "min(100%" in body  # a narrower screen gets one column, never a column wider than itself
    assert "max-width: 100%" in rule(".lightbox__image") and "width: 100%" in rule(".section-banner img")  # pictures never grow past their box
    assert "width: 100%" in rule(".video-frame__player, .video-frame iframe, .video-frame__poster")


def test_the_video_frame_has_a_fixed_shape_and_the_play_button_is_big_enough():
    assert "aspect-ratio: 16 / 9" in rule(".video-frame")
    assert re.search(r"width: (7\d|[89]\d)px; height: (7\d|[89]\d)px", rule(".video-embed__button"))


def test_the_public_pages_load_the_media_styles_and_script_once_and_the_script_carries_no_inline_code():
    base = (BASE / "ui" / "templates" / "ui" / "base_public.html").read_text(encoding="utf-8")
    assert base.count("website/media.css") == 1 and base.count("website/media.js") == 1
    assert re.search(r"<script src=\"\{% static 'website/media.js' %\}\" defer></script>", base)
    for name in ("video.html", "gallery.html", "section_banner.html", "video_slot.html", "home_video.html", "home_gallery.html", "slot_placeholder.html"):
        text = (BASE / "modules" / "website" / "templates" / "website" / "partials" / name).read_text(encoding="utf-8")
        body = re.sub(r"\{% comment %\}.*?\{% endcomment %\}", "", text, flags=re.S)
        assert not re.search(r"\son[a-z]+\s*=|javascript:|<script|<style", body), name
        assert "style=" not in body and not re.search(r"#[0-9a-fA-F]{6}\b", body), name  # no inline style, no colour in a template


@pytest.mark.parametrize("name", ["video.html", "gallery.html", "section_banner.html"])
def test_the_templates_leave_out_em_dashes(name):
    text = (BASE / "modules" / "website" / "templates" / "website" / "partials" / name).read_text(encoding="utf-8")
    assert chr(0x2014) not in text and chr(0x2013) not in text  # no em dash, no en dash (written as code points so this file has none either)
