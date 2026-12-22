"""Every pair of colours the brand colours can create, and the contrast each pair must reach (WCAG 2.2 level AA).

The office picks a primary and an accent colour, each for the light and the dark theme (`brand_colours.py`). A colour is not used in one place. The
accent is the colour of every link, so it lands on the page, on cards, on the soft panels of the footer, on a highlighted table row and on every
tinted panel (page headings, callouts, figures). It is also the outline that shows where the keyboard is. The primary colour is the fill of the
main buttons, which sit on the page and on cards, and it carries the button text. This file lists each of those pairs once, with the lowest
contrast it may have, and checks all of them when the colours are saved, in the theme they will be used in.

| Family | Pairs | Needs at least | Why |
|---|---|---|---|
| `accent-text` | the accent as text on 11 backgrounds | 4.5 to 1 | normal text (WCAG 1.4.3) |
| `focus-line` | the accent as the focus outline on the page and the card | 3 to 1 | focus indicator and non-text contrast (WCAG 2.4.11, 1.4.11) |
| `accent-fill` | the better of white or black text on the accent, when something is filled with it | 4.5 to 1 | normal text |
| `primary-edge` | the primary button fill against the page and the card | 3 to 1 | the edge of a control (WCAG 1.4.11) |
| `button-text` | the button text on the primary fill and on its hover fill | 4.5 to 1 | normal text |

The backgrounds are the surface tokens in `ui/static/ui/css/base.css`; a test keeps this file and that one equal. The tinted panels are the "-50"
tints of the five programme tones and the alert tone, which carry headings and links. The stronger "-100" tints are fills for chips, tags and
timetable blocks that draw their own text in the tone's ink, so the accent is never text on them and they are not checked.

A failing pair is refused with a sentence that names the pair, both colours and the ratio, and says whether to pick a darker or a lighter colour.
Some pairs cannot fail for any colour, because the button text is the better of white and black (never below 4.58 to 1) and moves further from
the fill on hover. They are still checked, so a later change to how the text or the hover shade is chosen cannot break them unseen.

This file has no Django in it, so the check can be used and tested on its own.
"""
import math
from collections import namedtuple

from . import brand_colours as colours

TEXT_MINIMUM = 4.5  # WCAG 1.4.3: normal text
EDGE_MINIMUM = 3.0  # WCAG 1.4.11 (non-text contrast) and 2.4.11 (focus appearance): the edge of a control, the focus outline

# key, words used in a sentence, CSS token, light value, dark value (the values in ui/static/ui/css/base.css)
_SURFACES = [
    ("page", "page background", "--paper", colours.PAPER["light"], colours.PAPER["dark"]),
    ("card", "card background", "--card", colours.CARD["light"], colours.CARD["dark"]),
    ("wash", "soft panel background", "--wash", "#F1F5FF", "#1B1826"),
    ("wash-2", "deeper soft panel background", "--wash-2", "#E8EEFC", "#262236"),
    ("hover-row", "highlighted table row", "--hover-row", "#F8FAFF", "#252236"),
    ("tint-sky", "sky tinted panel", "--sky-50", "#E7F1FF", "#10233F"),
    ("tint-bougainvillea", "bougainvillea tinted panel", "--bougainvillea-50", "#FDE7F1", "#3A1229"),
    ("tint-marigold", "marigold tinted panel", "--marigold-50", "#FFF4DE", "#3A2A0B"),
    ("tint-neem", "neem tinted panel", "--neem-50", "#E5F6EC", "#0F2E1D"),
    ("tint-lilac", "lilac tinted panel", "--lilac-50", "#EFEBFF", "#241D48"),
    ("tint-alert", "alert tinted panel", "--alert-50", "#FDECEC", "#3A1517"),
]
Surface = namedtuple("Surface", "key label token light dark")
SURFACES = [Surface(*row) for row in _SURFACES]
THEMES = ("light", "dark")
THEME_WORDS = colours.THEME_WORDS

Pair = namedtuple("Pair", "key family label foreground background minimum")
Result = namedtuple("Result", "pair foreground background ratio ok")


class Palette:
    """The colours of one theme that a role can put on a page. A role the office did not set has None for its colours and is not checked."""

    def __init__(self, accent_ink=None, accent_line=None, brand=None, brand_fg=None, brand_hover=None):
        self.accent_ink = accent_ink      # link text (--accent-ink)
        self.accent_line = accent_line    # the focus outline and any fill (--accent)
        self.brand = brand                # the main button fill (--brand)
        self.brand_fg = brand_fg          # the text on it (--brand-fg)
        self.brand_hover = brand_hover    # its hover fill (--brand-hover)

    @property
    def accent_fill_text(self):
        """The better of white and black on a surface filled with the accent."""
        return colours.button_text(self.accent_line) if self.accent_line else None


def accent_palette(colour):
    """The palette an accent colour makes: `colours.css` sets both `--accent` and `--accent-ink` to it."""
    return Palette(accent_ink=colour, accent_line=colour)


def primary_palette(colour, text=None):
    """The palette a primary colour makes: the fill, the better of white or black as text (or `text`, to test a bad choice) and the hover shade."""
    return Palette(brand=colour, brand_fg=text or colours.button_text(colour), brand_hover=colours.hover_fill(colour))


def shipped_palette(theme):
    """The palette of the colours that ship with the site in `theme` (the values `base.css` gives, kept in `colours.SHIPPED`)."""
    shipped = colours.SHIPPED[theme]
    return Palette(shipped["accent_ink"], shipped["accent"], shipped["brand"], shipped["brand_fg"], shipped["brand_hover"])


def _pairs():
    found = []
    for surface in SURFACES:
        found.append(Pair(f"accent-text:{surface.key}", "accent-text", f"Accent as link text on the {surface.label}", "accent_ink", surface.key, TEXT_MINIMUM))
    for surface in SURFACES[:2]:
        found.append(Pair(f"focus-line:{surface.key}", "focus-line", f"Accent as the keyboard focus outline on the {surface.label}", "accent_line", surface.key, EDGE_MINIMUM))
    found.append(Pair("accent-fill:text", "accent-fill", "Text on a panel filled with the accent", "accent_fill_text", "accent_line", TEXT_MINIMUM))
    for surface in SURFACES[:2]:
        found.append(Pair(f"primary-edge:{surface.key}", "primary-edge", f"Main button fill against the {surface.label}", "brand", surface.key, EDGE_MINIMUM))
    found.append(Pair("button-text:fill", "button-text", "Button text on the main button fill", "brand_fg", "brand", TEXT_MINIMUM))
    found.append(Pair("button-text:hover", "button-text", "Button text on the hovered button fill", "brand_fg", "brand_hover", TEXT_MINIMUM))
    return found


PAIRS = _pairs()
PAIR_KEYS = [pair.key for pair in PAIRS]
_SURFACE_BY_KEY = {surface.key: surface for surface in SURFACES}


def _colour(palette, theme, name):
    if name in _SURFACE_BY_KEY:
        return getattr(_SURFACE_BY_KEY[name], theme)
    return getattr(palette, name)


def results(palette, theme):
    """Every pair the palette creates in `theme`, as `Result(pair, foreground, background, ratio, ok)`. A pair with a colour that is not set is left out."""
    found = []
    for pair in PAIRS:
        foreground, background = _colour(palette, theme, pair.foreground), _colour(palette, theme, pair.background)
        if foreground and background:
            got = colours.ratio(foreground, background)
            found.append(Result(pair, foreground, background, got, got >= pair.minimum))
    return found


def failures(palette, theme):
    """The pairs of `results` that fall short of their minimum."""
    return [item for item in results(palette, theme) if not item.ok]


# --- the sentences ---------------------------------------------------------------------------------------------------------------

def _shown(value):
    """A ratio for a sentence, cut down (never rounded up) to one decimal, so that a failing 4.46 is never printed as the 4.5 it needs."""
    return f"{math.floor(value * 10) / 10:.1f}"


def _minimum(value):
    return f"{value:g}"


def _direction(theme):
    return ("pale", "darker") if theme == "light" else ("dark", "lighter")


def _background(pair):
    return _SURFACE_BY_KEY[pair.background].label if pair.background in _SURFACE_BY_KEY else ""


def _sentence(worst, others, theme):
    """One plain sentence for a failing pair of a family: the pair, both colours, the ratio, the minimum and what to do."""
    pair, fg, bg, got = worst.pair, worst.foreground, worst.background, _shown(worst.ratio)
    place, need = THEME_WORDS[theme], _minimum(pair.minimum)
    kind, advice = _direction(theme)
    more = f" It also falls short on {others} other background{'s' if others > 1 else ''}." if others else ""
    if pair.family == "accent-text":
        return (f"As link text this accent colour ({fg}) has a contrast of {got} to 1 against the {_background(pair)} ({bg}) in the {place}. "
                f"It needs at least {need} to 1. It is too {kind} there; choose a {advice} colour.{more}")
    if pair.family == "focus-line":
        return (f"As the keyboard focus outline this accent colour ({fg}) has a contrast of {got} to 1 against the {_background(pair)} ({bg}) in the {place}. "
                f"It needs at least {need} to 1 so that people who use the keyboard can see where they are. It is too {kind} there; choose a {advice} colour.{more}")
    if pair.family == "accent-fill":
        return (f"Text ({fg}) on a panel filled with this accent colour ({bg}) would have a contrast of {got} to 1 in the {place}. "
                f"It needs at least {need} to 1. Choose a lighter or a darker colour.")
    if pair.family == "primary-edge":
        return (f"The main button fill ({fg}) has a contrast of {got} to 1 against the {_background(pair)} ({bg}) in the {place}, so the edge of the button would be hard to see. "
                f"It needs at least {need} to 1. It is too {kind} there; choose a {advice} colour.{more}")
    label = "hovered button" if pair.key.endswith("hover") else "button"
    return (f"The {label} text ({fg}) would have a contrast of {got} to 1 on this primary colour ({bg}) in the {place}. "
            f"It needs at least {need} to 1. Choose a lighter or a darker colour.")


def sentences(failed, theme):
    """Plain sentences for the failing pairs: one per family, for the first of its pairs that fails (the page comes first, then the card, then the
    others, in the order of `PAIRS`), naming how many other backgrounds fall short too."""
    families = {}
    for item in failed:
        families.setdefault(item.pair.family, []).append(item)
    return [_sentence(items[0], len(items) - 1, theme) for items in families.values()]


def accent_problems(colour, theme):
    """Sentences saying why this accent colour cannot be used in `theme`, or [] when it is fine (every `accent-text`, `focus-line` and `accent-fill` pair)."""
    return sentences(failures(accent_palette(colour), theme), theme)


def primary_problems(colour, theme):
    """Sentences saying why this primary colour cannot be used in `theme`, or [] when it is fine (every `primary-edge` and `button-text` pair)."""
    return sentences(failures(primary_palette(colour), theme), theme)


# --- the table for the guides ----------------------------------------------------------------------------------------------------

def markdown_tables():
    """Two Markdown tables: the backgrounds, and every pair with the contrast the shipped
    colours reach in each theme."""
    lines = ["| Background | Token in `base.css` | Light theme | Dark theme |", "|---|---|---|---|"]
    lines += [f"| {surface.label.capitalize()} | `{surface.token}` | `{surface.light}` | `{surface.dark}` |" for surface in SURFACES]
    lines += ["", "| Pair | Needs at least | Shipped colours, light | Shipped colours, dark |", "|---|---|---|---|"]
    shown = {theme: {item.pair.key: item for item in results(shipped_palette(theme), theme)} for theme in THEMES}
    for pair in PAIRS:
        cells = [f"{shown[theme][pair.key].ratio:.1f} to 1" for theme in THEMES]
        lines.append(f"| {pair.label} | {_minimum(pair.minimum)} to 1 | {cells[0]} | {cells[1]} |")
    return "\n".join(lines)
