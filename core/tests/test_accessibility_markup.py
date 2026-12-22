"""Guards for the accessibility fixes that the browser check (scripts/dev/keyboard_check.py) found, so they cannot quietly come back:
form fields tied to their hints and errors, a visible focus outline wherever focus is styled, no unnamed side columns, and the names and states of the
shared controls (quick-find, the theme switch, the account button, the phone menus).

The browser check is the proof for behaviour (focus moves, Escape works); these tests read the markup and the style sheets, which is what a refactor breaks first.
"""
import re
from pathlib import Path

import pytest
from django import forms
from django.template import Context, Template

from core.tests.test_sessions import signed_in

ROOT = Path(__file__).resolve().parents[2]


class Demo(forms.Form):
    name = forms.CharField(label="Full name", help_text="As on your marksheet")
    kind = forms.ChoiceField(label="Which kind", choices=[("a", "A"), ("b", "B")], widget=forms.RadioSelect)
    agree = forms.BooleanField(label="I agree")
    note = forms.CharField(label="Note", required=False)


def render_field(form, name, **options):
    extra = "".join(f' {key}="{value}"' for key, value in options.items())
    return Template("{% field form." + name + extra + " %}").render(Context({"form": form}))


# --- form fields ----------------------------------------------------------------------------------

def test_a_hint_is_tied_to_its_field():
    html = render_field(Demo(), "name")
    assert 'aria-describedby="id_name_helptext"' in html and 'id="id_name_helptext"' in html and "As on your marksheet" in html


def test_a_hint_given_in_the_template_is_tied_to_its_field():
    html = render_field(Demo(), "note", hint="Optional")
    assert 'aria-describedby="id_note_helptext"' in html and 'id="id_note_helptext"' in html


def test_an_error_is_tied_to_its_field_and_the_field_is_marked_invalid():
    form = Demo(data={})
    assert not form.is_valid()
    html = render_field(form, "name")
    assert 'aria-invalid="true"' in html
    assert 'aria-describedby="id_name_helptext id_name_error"' in html
    assert re.search(r'<div id="id_name_error" role="alert">\s*<div class="field__error">.*This field is required', html, re.S)


def test_every_id_a_field_points_at_exists_in_what_the_tag_prints():
    form = Demo(data={})
    form.is_valid()
    for name in ("name", "agree", "note", "kind"):
        html = render_field(form, name)
        for ids in re.findall(r'aria-describedby="([^"]+)"', html):
            for one in ids.split():
                assert f'id="{one}"' in html, (name, one)


def test_a_field_with_nothing_to_point_at_has_no_describedby():
    assert "aria-describedby" not in render_field(Demo(), "note")


def test_a_group_of_radio_buttons_is_a_named_group_and_carries_the_error():
    form = Demo(data={})
    form.is_valid()
    html = render_field(form, "kind")
    assert 'role="group" aria-labelledby="id_kind_label"' in html and 'id="id_kind_label"' in html
    assert 'aria-describedby="id_kind_error"' in html and 'id="id_kind_error"' in html
    assert "for=" not in html.split("</label>")[0]  # the group label points at no single button


def test_a_single_tick_box_gets_the_same_ties():
    form = Demo(data={})
    form.is_valid()
    html = render_field(form, "agree")
    assert 'aria-invalid="true"' in html and 'aria-describedby="id_agree_error"' in html


# --- focus is never styled away ---------------------------------------------------------------------

CSS_FILES = sorted(p for pattern in ("ui/static/ui/css/*.css", "modules/*/static/*/*.css") for p in ROOT.glob(pattern))


def rules(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.findall(r"([^{}]+)\{([^{}]*)\}", text)


def test_focus_styles_keep_a_solid_outline_in_the_focus_colour():
    broken = []
    for path in CSS_FILES:
        for selector, body in rules(path.read_text(encoding="utf-8")):
            if ":focus" in selector and re.search(r"outline:\s*(none|0)\b", body) and "--focus-line" not in body:
                broken.append(f"{path.name}: {selector.strip()[:60]}")
    assert not broken, "a focus rule removes the outline without putting the focus colour back: " + "; ".join(broken)


def test_the_focus_colour_token_exists_and_the_global_rule_uses_it():
    base = (ROOT / "ui/static/ui/css/base.css").read_text(encoding="utf-8")
    assert re.search(r"--focus-line:\s*var\(--accent\)", base)
    assert re.search(r":focus-visible\s*\{[^}]*outline:\s*2px solid var\(--focus-line\)", base)


def test_focus_on_a_video_is_drawn_where_the_clipping_frame_cannot_cut_it():
    public = (ROOT / "ui/static/ui/css/public.css").read_text(encoding="utf-8")
    media = (ROOT / "modules/website/static/website/media.css").read_text(encoding="utf-8")
    assert "overflow: hidden" in re.search(r"\.video-frame \{[^}]*\}", media).group(0)  # the reason: the frame clips what lies outside it
    assert re.search(r"\.video-frame \.video-frame__player:focus-visible\s*\{[^}]*outline-offset:\s*-\d", public)
    # the poster covers the link, so the frame is a layer above it: a dark and a light line over any picture
    assert re.search(r"\.video-frame \.video-embed__play:focus-visible::after\s*\{[^}]*border:[^;]*var\(--ink\)[^}]*box-shadow:[^;]*var\(--on-ink\)", public)


def test_a_gallery_is_one_named_region_and_its_title_does_not_skip_a_heading_level():
    from django.template.loader import render_to_string

    gallery = {"title": "On campus", "photos": [{"full": "/a.jpg", "thumb": "/a.webp", "width": 300, "height": 200, "alt": "A lecture", "caption": ""}]}
    own_title = render_to_string("website/partials/gallery.html", {"gallery": gallery})
    assert '<h2 class="photo-gallery__title as-h3">On campus</h2>' in own_title and 'aria-label="On campus"' in own_title and "<h3" not in own_title
    under_a_heading = render_to_string("website/partials/gallery.html", {"gallery": gallery, "hide_title": True})  # the home page prints its own heading and names the section
    assert 'data-gallery aria-label' not in under_a_heading and "photo-gallery__title" not in under_a_heading


def test_the_quick_find_box_has_a_visible_cursor_marker_because_it_has_no_outline():
    portal = (ROOT / "ui/static/ui/css/portal.css").read_text(encoding="utf-8")
    assert ".finder__input:focus-within" in portal and ".finder__hit.is-active" in portal


def test_no_style_sheet_uses_a_raw_colour_for_the_focus_outline():
    for path in CSS_FILES:
        for selector, body in rules(path.read_text(encoding="utf-8")):
            if ":focus" in selector:
                for line in re.findall(r"outline(?:-color)?:[^;]+", body):
                    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", line) or path.name == "home.css", (path.name, selector.strip()[:50], line)


# --- names that hold the words on screen (WCAG 2.5.3) ----------------------------------------------

def test_an_attendance_tile_name_holds_every_word_shown_on_the_tile():
    html = (ROOT / "modules/attendance/templates/attendance/register.html").read_text(encoding="utf-8")
    opening = re.search(r'<button class="reg-tile"[^>]*>', html, re.S).group(0)
    tile = re.search(r'<button class="reg-tile".*?</button>', html, re.S).group(0)
    assert "exam_roll_no" in opening and "label(marks" in opening  # the name, the roll and the mark are on screen, so they are in the name
    assert "Checked in with the code" in tile and "checked in with the code" in opening  # the small line shown for a QR check-in too
    # axe reads the words on screen as one string: "Das25040105" when the name and the roll touch in the markup, which is not in the name "Das 25040105"
    css = (ROOT / "modules/attendance/static/attendance/attendance.css").read_text(encoding="utf-8")
    assert 'data-initials="{{ s.full_name|initials }}"></span>' in tile and ".reg-tile .avatar[data-initials]::before { content: attr(data-initials); }" in css  # initials drawn by CSS: axe counts hidden text as shown
    assert "reg-tile__name\">{{ s.full_name }}</span><span" not in html and html.count("</span>\n        <span class=\"reg-tile__roll\">") == 2


# --- landmarks: no side column without a name -------------------------------------------------------

def test_a_side_column_inside_a_page_is_not_an_unnamed_landmark():
    unnamed = []
    for path in ROOT.glob("modules/*/templates/**/*.html"):
        for tag in re.findall(r"<aside\b[^>]*>", path.read_text(encoding="utf-8")):
            if "aria-label" not in tag and "aria-labelledby" not in tag:
                unnamed.append(path.name)
    assert not unnamed, "use a div, or name the aside: " + ", ".join(unnamed)


# --- names and states of the shared controls --------------------------------------------------------

@pytest.fixture
def portal_html(person):
    return signed_in(person.email).get("/portal/account/").content.decode()


def test_the_quick_find_box_is_a_named_combobox_with_a_live_results_area(portal_html):
    assert 'role="combobox"' in portal_html and 'aria-label="Search pages, people, courses, requests"' in portal_html
    assert 'aria-controls="finder-results"' in portal_html and re.search(r'id="finder-results" aria-live="polite"', portal_html)


def test_the_theme_switch_is_a_toggle_with_a_state(portal_html):
    assert re.search(r'data-theme-toggle aria-label="Dark theme" aria-pressed="false"', portal_html)


def test_the_account_button_is_named_after_the_person_and_its_initials_are_an_image(portal_html):
    # The initials are drawn as an image whose name is "Your account, <person>": axe reads text inside an aria-hidden box as the visible label (and
    # then finds it missing from the name), but not text inside an image.
    assert re.search(r'<span role="img" aria-label="Your account, Pat" class="avatar avatar--sm', portal_html)


def test_the_phone_menu_button_says_whether_the_menu_is_open(portal_html):
    assert 'x-ref="menuButton"' in portal_html and ':aria-expanded="navOpen"' in portal_html and 'aria-controls="sidebar"' in portal_html


def test_the_page_has_one_quiet_live_region_for_what_a_filter_changed(portal_html):
    assert portal_html.count('id="fcb-live"') == 1 and 'id="fcb-live" role="status" aria-live="polite"' in portal_html


def test_the_public_phone_menu_is_wired_for_the_keyboard(client, db):
    html = client.get("/security/").content.decode()
    assert 'aria-controls="site-sheet"' in html and 'id="site-sheet"' in html and "closeMenu" in html and "openMenu" in html


# --- moving content can be paused (WCAG 2.2.2) --------------------------------------------------------

def test_every_public_page_has_a_pause_button_that_starts_hidden(client, db):
    html = client.get("/security/").content.decode()
    assert re.search(r'<button type="button" data-motion-toggle aria-pressed="false" hidden>Pause moving content</button>', html)


def test_the_script_and_the_style_for_pausing_exist():
    script = (ROOT / "ui/static/ui/js/motion.js").read_text(encoding="utf-8")
    style = (ROOT / "ui/static/ui/css/public.css").read_text(encoding="utf-8")
    assert "setupPause" in script and "motion-paused" in script and "data-motion-toggle" in script
    assert re.search(r"\.motion-paused \*[^{]*\{\s*animation-play-state:\s*paused !important", style)


def test_the_decorative_movement_that_portal_pages_can_show_stops_by_itself():
    """The pause button is in the public footer only. Movement that portal pages can show (the "Now" chip on a student's day, the current step of a PhD journey, the band
    of the ID card) runs a few times, or once, and stops, which is under the five seconds WCAG 2.2.2 draws the line at for one pass. An endless one would need a pause
    button there. Found by the keyboard check on the student portal home during class hours: the chip is only on the page while a lesson is on."""
    chips = (ROOT / "ui/static/ui/css/components.css").read_text(encoding="utf-8")
    journey = (ROOT / "modules/phd/static/phd/phd.css").read_text(encoding="utf-8")
    card = (ROOT / "modules/services/static/services/services.css").read_text(encoding="utf-8")
    for source, name in ((chips, "pulse-dot"), (journey, "jr-pulse"), (card, "idcard-band")):
        lines = [line for line in source.splitlines() if re.search(r"animation:\s*" + name, line)]
        assert lines, name
        for line in lines:
            assert "infinite" not in line.split("/*")[0], line  # the comment that explains it may say the word


def test_a_form_that_comes_back_with_errors_puts_focus_on_the_first_one_even_after_the_skip_link():
    script = (ROOT / "ui/static/ui/js/app.js").read_text(encoding="utf-8")
    assert 'document.addEventListener("DOMContentLoaded", function () { focusFirstError(document, false); })' in script
    # the form is sent from an address that still ends in "#main": the browser scrolls to the target after load and drops focus, so it is put back at load
    assert re.search(r'window\.addEventListener\("load", function \(\) \{[^}]*document\.activeElement === document\.body[^}]*focusFirstError\(document, false\)', script)


def test_an_error_message_is_announced_at_once_and_stays_until_dismissed():
    script = (ROOT / "ui/static/ui/js/app.js").read_text(encoding="utf-8")
    toasts = (ROOT / "ui/templates/ui/components/toasts.html").read_text(encoding="utf-8")
    assert 'kind === "error" ? "alert" : "status"' in script and "toast--error" in script
    assert "{% if message.tags == 'error' %}alert{% else %}status{% endif %}" in toasts
