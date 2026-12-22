"""The contrast check for the brand colours (modules/website/brand_colours.py): bad colours are refused with the ratio, good ones pass, and
the CSS it writes only touches the tokens that base.css declares."""
import re
from pathlib import Path

import pytest
from django.conf import settings

from modules.website import brand_colours as colours


def test_a_hex_value_is_normalised_and_anything_else_is_refused():
    assert colours.normalise("#abc") == "#AABBCC"
    assert colours.normalise(" 1b64c9 ") == "#1B64C9"
    for bad in ("", "red", "#12", "#GGGGGG", "rgb(1,2,3)", "#1234567", "url(x)"):
        with pytest.raises(ValueError):
            colours.normalise(bad)


def test_the_ratio_matches_the_wcag_reference_values():
    assert colours.ratio("#000000", "#FFFFFF") == pytest.approx(21.0)
    assert colours.ratio("#FFFFFF", "#FFFFFF") == pytest.approx(1.0)
    assert colours.ratio("#777777", "#FFFFFF") == pytest.approx(4.48, abs=0.02)  # the well known "just fails" grey


def test_a_pale_accent_is_refused_in_the_light_theme_and_the_sentence_names_the_ratio():
    problems = colours.accent_problems("#FFD54F", "light")
    assert problems and re.search(r"\d\.\d to 1", problems[0]) and "4.5 to 1" in problems[0]
    assert "darker" in problems[0] and "light theme" in problems[0]


def test_a_dark_accent_is_refused_in_the_dark_theme():
    problems = colours.accent_problems("#1B3A8A", "dark")
    assert problems and "lighter" in problems[0] and "dark theme" in problems[0]


def test_good_accents_pass_in_their_own_theme():
    assert colours.accent_problems("#B3105E", "light") == []   # the shipped accent ink, light
    assert colours.accent_problems("#FF7DB8", "dark") == []    # the shipped accent ink, dark


def test_the_same_accent_can_pass_in_one_theme_and_fail_in_the_other():
    assert colours.accent_problems("#FF7DB8", "light")
    assert colours.accent_problems("#B3105E", "dark")


def test_the_button_text_is_the_better_of_white_and_black_and_always_reaches_the_minimum():
    assert colours.button_text("#D81B72") == colours.WHITE
    assert colours.button_text("#FFD54F") == colours.BLACK
    for fill in ("#D81B72", "#FFD54F", "#2E8BFF", "#777777", "#1FA65A", "#FFA91F"):
        assert colours.ratio(fill, colours.button_text(fill)) >= colours.MINIMUM
        assert colours.ratio(colours.hover_fill(fill), colours.button_text(fill)) >= colours.MINIMUM  # the hover shade keeps the same text


def test_the_hover_fill_moves_away_from_the_text_colour():
    assert colours.luminance(colours.hover_fill("#D81B72")) < colours.luminance("#D81B72")
    assert colours.luminance(colours.hover_fill("#FFD54F")) > colours.luminance("#FFD54F")


def test_no_colour_chosen_writes_no_css():
    assert colours.css() == ""


def test_the_css_sets_only_declared_tokens_light_first_then_dark():
    out = colours.css("#D81B72", "#FF7DB8", "#B3105E", "#FF7DB8")
    assert out.index(":root, .theme-light") < out.index('[data-theme="dark"]')
    base = (Path(settings.BASE_DIR) / "ui" / "static" / "ui" / "css" / "base.css").read_text(encoding="utf-8")
    for token in set(re.findall(r"(--[a-z-]+):", out)):
        assert f"{token}:" in base, f"{token} is not declared in base.css"


def test_a_light_colour_with_no_dark_colour_does_not_leak_into_the_dark_theme():
    """The light block is written for :root, which the dark theme inherits, so the dark block pins the shipped dark values."""
    out = colours.css(primary_light="#D81B72", accent_light="#B3105E")
    light, dark = out.split("\n")
    assert light.startswith(":root, .theme-light") and dark.startswith(':root[data-theme="dark"]')
    assert "--accent-ink: #B3105E" in light and "--accent-ink: #FF7DB8" in dark and "--brand-hover: #B3105E" in dark
    assert "--focus-ring: 0 0 0 3px rgba(255, 125, 184, 0.35)" in dark


def test_a_dark_colour_with_no_light_colour_leaves_the_light_theme_alone():
    out = colours.css(accent_dark="#FF7DB8")
    assert out.startswith(':root[data-theme="dark"]') and ":root, .theme-light" not in out and "--brand" not in out


def test_a_role_that_is_set_only_for_light_pins_only_that_role_in_the_dark_block():
    dark = colours.css(primary_light="#D81B72").split("\n")[1]
    assert "--brand:" in dark and "--accent" not in dark


def test_the_backgrounds_used_for_the_check_are_the_ones_in_base_css():
    base = (Path(settings.BASE_DIR) / "ui" / "static" / "ui" / "css" / "base.css").read_text(encoding="utf-8")
    light, dark = base.split(':root[data-theme="dark"]')[0], base.split(':root[data-theme="dark"]')[1].split("}")[0]
    for token, table in (("--paper", colours.PAPER), ("--card", colours.CARD)):
        assert re.search(rf"{token}:\s*{table['light']}", light, re.I)
        assert re.search(rf"{token}:\s*{table['dark']}", dark, re.I)
