"""Every colour pair the brand colours can create (modules/website/brand_contrast.py): each is checked, a failing colour is refused for each pair with a
plain sentence, a passing one is accepted, and the colours that ship with the site pass every pair in both themes."""
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.core.exceptions import ValidationError

from modules.website import brand_colours as colours
from modules.website import brand_contrast as contrast

BASE = Path(settings.BASE_DIR)
THEMES = ("light", "dark")
WALK = [(pair.key, theme) for pair in contrast.PAIRS for theme in THEMES]


# --- base.css, read the way a browser reads it -----------------------------------------------------------------------------------

def _block(css, opening):
    return re.sub(r"/\*.*?\*/", "", css.split(opening)[1].split("\n}")[0], flags=re.S)


def _declared(block):
    return {name: value.strip() for name, value in re.findall(r"(--[a-z0-9-]+):\s*([^;]+);", block)}


@pytest.fixture(scope="module")
def tokens():
    """(light, dark) declarations of base.css. The dark block only overrides; a `var(--x)` is read in the theme being asked about."""
    css = (BASE / "ui" / "static" / "ui" / "css" / "base.css").read_text(encoding="utf-8")
    return _declared(_block(css, ":root, .theme-light {")), _declared(_block(css, ':root[data-theme="dark"] {'))


def resolve(tokens, name, theme):
    light, dark = tokens
    value = dark[name] if theme == "dark" and name in dark else light[name]
    inner = re.fullmatch(r"var\((--[a-z0-9-]+)\)", value)
    return resolve(tokens, inner.group(1), theme) if inner else value


# --- the list of pairs ---------------------------------------------------------------------------------------------------------

def test_there_are_eighteen_pairs_in_five_families_and_their_keys_are_unique():
    assert len(contrast.PAIRS) == 18 and len(set(contrast.PAIR_KEYS)) == 18
    assert {pair.family for pair in contrast.PAIRS} == {"accent-text", "focus-line", "accent-fill", "primary-edge", "button-text"}
    assert [pair.minimum for pair in contrast.PAIRS if pair.family in ("accent-text", "accent-fill", "button-text")] == [4.5] * 14
    assert [pair.minimum for pair in contrast.PAIRS if pair.family in ("focus-line", "primary-edge")] == [3.0] * 4


def test_the_backgrounds_are_the_surface_tokens_in_base_css(tokens):
    for surface in contrast.SURFACES:
        for theme in THEMES:
            assert resolve(tokens, surface.token, theme).upper() == getattr(surface, theme), f"{surface.token} in the {theme} theme"


def test_the_shipped_colours_are_what_base_css_gives_when_nothing_is_chosen(tokens):
    """`SHIPPED` is what the dark block pins when only a light colour is set, so it must be what a browser would show with no override."""
    names = {"brand": "--brand", "brand_fg": "--brand-fg", "brand_hover": "--brand-hover", "accent": "--accent", "accent_ink": "--accent-ink"}
    for theme in THEMES:
        for key, token in names.items():
            assert resolve(tokens, token, theme).upper() == colours.SHIPPED[theme][key], f"{token} in the {theme} theme"
        assert re.sub(r"\s+", " ", resolve(tokens, "--focus-ring", theme)) == colours.SHIPPED[theme]["focus_ring"]


# --- the colours that ship pass every pair ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("theme", THEMES)
def test_the_shipped_colours_pass_every_pair_in_the_theme_they_are_used_in(theme):
    palette = contrast.shipped_palette(theme)
    found = contrast.results(palette, theme)
    assert len(found) == len(contrast.PAIRS)  # every pair is created by the default site, so every pair is looked at
    assert [f"{item.pair.key} {item.ratio:.2f}" for item in found if not item.ok] == []


@pytest.mark.parametrize("theme", THEMES)
def test_the_tokens_in_base_css_themselves_pass_every_pair(tokens, theme):
    """The same check, but with the colours read from base.css rather than from our copy of them: the default site never fails its own check."""
    palette = contrast.Palette(resolve(tokens, "--accent-ink", theme).upper(), resolve(tokens, "--accent", theme).upper(),
                               resolve(tokens, "--brand", theme).upper(), resolve(tokens, "--brand-fg", theme).upper(),
                               resolve(tokens, "--brand-hover", theme).upper())
    assert contrast.failures(palette, theme) == []


# --- every pair refuses a failing colour and accepts a passing one ----------------------------------------------------------------

def _towards(colour, other, share):
    return colours._mix(colour, other, share)


def _just_failing(start, background, minimum):
    """(failing colour, passing colour just before it): `start` moved towards `background` in steps of 1 per cent until its contrast drops below `minimum`."""
    previous = start
    for step in range(1, 101):
        candidate = _towards(start, background, step / 100)
        if colours.ratio(candidate, background) < minimum:
            return candidate, previous
        previous = candidate
    raise AssertionError("the colour never failed")


def _palette_for(pair, colour):
    if pair.family in ("accent-text", "focus-line"):
        return contrast.accent_palette(colour)
    return contrast.primary_palette(colour)


@pytest.mark.parametrize("key,theme", [(key, theme) for key, theme in WALK if key.split(":")[0] in ("accent-text", "focus-line", "primary-edge")])
def test_a_colour_that_just_fails_a_pair_is_refused_for_that_pair_and_the_one_before_it_is_accepted(key, theme):
    pair = next(item for item in contrast.PAIRS if item.key == key)
    shipped = contrast.shipped_palette(theme)
    start = shipped.brand if pair.family == "primary-edge" else shipped.accent_ink if pair.family == "accent-text" else shipped.accent_line
    background = getattr(contrast._SURFACE_BY_KEY[pair.background], theme)
    failing, passing = _just_failing(start, background, pair.minimum)
    refused = {item.pair.key for item in contrast.failures(_palette_for(pair, failing), theme)}
    accepted = {item.pair.key for item in contrast.failures(_palette_for(pair, passing), theme)}
    assert key in refused
    assert key not in accepted


@pytest.mark.parametrize("theme", THEMES)
def test_the_accent_fill_pair_refuses_unreadable_text_and_accepts_the_better_of_white_or_black(theme):
    bad = SimpleNamespace(accent_ink=None, accent_line="#D81B72", accent_fill_text="#777777", brand=None, brand_fg=None, brand_hover=None)
    assert [item.pair.key for item in contrast.failures(bad, theme)] == ["accent-fill:text"]
    assert "accent-fill:text" not in {item.pair.key for item in contrast.failures(contrast.accent_palette("#D81B72"), theme)}


@pytest.mark.parametrize("key", ["button-text:fill", "button-text:hover"])
@pytest.mark.parametrize("theme", THEMES)
def test_the_button_text_pairs_refuse_unreadable_text_and_accept_the_better_of_white_or_black(key, theme):
    bad = contrast.primary_palette("#D81B72", text="#777777")
    assert key in {item.pair.key for item in contrast.failures(bad, theme)}
    good = contrast.primary_palette("#D81B72")
    assert key not in {item.pair.key for item in contrast.failures(good, theme)}


def test_every_pair_has_a_test_above():
    """The tests above are parametrised over `PAIRS` and `THEMES`; this says so in one place, so a pair added later is picked up."""
    covered = {key for key, _ in WALK}
    assert covered == set(contrast.PAIR_KEYS)
    families_with_a_real_colour_that_can_fail = {"accent-text", "focus-line", "primary-edge"}
    assert {pair.family for pair in contrast.PAIRS} - families_with_a_real_colour_that_can_fail == {"accent-fill", "button-text"}


def test_no_colour_at_all_can_fail_the_button_text_or_the_accent_fill_pairs():
    """Why those pairs are tested with a bad text colour: the text is the better of white or black, which always reaches 4.58 to 1. A sweep of
    the colour cube, in both themes, proves it."""
    steps = (0, 51, 102, 153, 204, 255)
    for red in steps:
        for green in steps:
            for blue in steps:
                colour = f"#{red:02X}{green:02X}{blue:02X}"
                for theme in THEMES:
                    families = {item.pair.family for item in contrast.failures(contrast.primary_palette(colour), theme)}
                    assert "button-text" not in families, colour
                    assert "accent-fill" not in {item.pair.family for item in contrast.failures(contrast.accent_palette(colour), theme)}, colour


# --- the sentences ----------------------------------------------------------------------------------------------------------------

def test_a_refusal_names_the_pair_both_colours_the_ratio_the_minimum_and_what_to_do():
    sentence = contrast.accent_problems("#FFD54F", "light")[0]
    assert "As link text" in sentence and "#FFD54F" in sentence and "page background (#FBFCFE)" in sentence
    assert re.search(r"contrast of \d\.\d to 1", sentence) and "at least 4.5 to 1" in sentence and "choose a darker colour" in sentence
    assert "light theme" in sentence and "falls short on 10 other backgrounds" in sentence


def test_a_ratio_just_under_the_minimum_is_never_printed_as_the_minimum():
    failing, _ = _just_failing("#B3105E", "#FFFFFF", 4.5)
    assert colours.ratio(failing, "#FFFFFF") < 4.5
    sentence = contrast.accent_problems(failing, "light")[0]
    assert "of 4.5 to 1" not in sentence and "at least 4.5 to 1" in sentence


def test_the_dark_theme_asks_for_a_lighter_colour_and_names_the_dark_surface():
    sentence = contrast.accent_problems("#1B3A8A", "dark")[0]
    assert "dark theme" in sentence and "choose a lighter colour" in sentence and "too dark there" in sentence and "#14121C" in sentence


def test_a_focus_outline_sentence_says_why_it_matters():
    sentence = next(text for text in contrast.accent_problems("#FFD54F", "light") if "focus outline" in text)
    assert "keyboard" in sentence and "at least 3 to 1" in sentence and "#FFD54F" in sentence


def test_a_pale_primary_colour_is_refused_because_the_button_edge_would_not_show():
    sentence = contrast.primary_problems("#FFD54F", "light")[0]
    assert "main button fill (#FFD54F)" in sentence and "edge of the button" in sentence and "at least 3 to 1" in sentence and "darker" in sentence
    assert contrast.primary_problems("#D81B72", "light") == []


def test_a_dark_primary_colour_is_refused_in_the_dark_theme():
    sentence = contrast.primary_problems("#3B2A8A", "dark")[0]
    assert "dark theme" in sentence and "lighter" in sentence


def test_the_button_text_sentence_keeps_its_old_words():
    bad = contrast.primary_palette("#D81B72", text="#777777")
    sentence = contrast.sentences([item for item in contrast.failures(bad, "light") if item.pair.key == "button-text:fill"], "light")[0]
    assert sentence.startswith("The button text (#777777) would have a contrast of") and "on this primary colour (#D81B72)" in sentence
    assert "Choose a lighter or a darker colour." in sentence


def test_one_sentence_is_written_for_each_family_that_fails_not_one_for_each_pair():
    texts = contrast.accent_problems("#FFD54F", "light")
    assert len(texts) == 2 and texts[0].startswith("As link text") and texts[1].startswith("As the keyboard focus outline")


# --- the settings form uses all of it ----------------------------------------------------------------------------------------------

def test_saving_refuses_a_primary_colour_whose_button_edge_does_not_show_and_names_the_field(brand_row):
    brand_row.primary_light = "#FFD54F"
    with pytest.raises(ValidationError) as caught:
        brand_row.full_clean()
    assert "edge of the button" in " ".join(caught.value.message_dict["primary_light"])


def test_saving_refuses_a_light_accent_in_the_dark_slot_and_a_dark_accent_in_the_light_slot(brand_row):
    brand_row.accent_dark, brand_row.accent_light = "#B3105E", "#FF7DB8"
    with pytest.raises(ValidationError) as caught:
        brand_row.full_clean()
    assert set(caught.value.message_dict) == {"accent_dark", "accent_light"}


def test_saving_accepts_the_shipped_colours_in_every_slot(brand_row):
    light, dark = colours.SHIPPED["light"], colours.SHIPPED["dark"]
    brand_row.primary_light, brand_row.primary_dark = light["brand"], dark["brand"]
    brand_row.accent_light, brand_row.accent_dark = light["accent_ink"], dark["accent_ink"]
    brand_row.full_clean()


# --- the guides --------------------------------------------------------------------------------------------------------------------
