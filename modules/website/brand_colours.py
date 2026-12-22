"""Brand colours: reading a hex value, the WCAG contrast maths, and the CSS that applies the colours.

The office picks two colours in Settings, Brand and media, each with a light and a dark value:

- Primary is the fill of the main buttons (`.btn--primary`). The button text is white or black, whichever reads better on it.
- Accent is the colour of links, link hovers and the keyboard focus outline. It is used as text, so it must read on every background it lands on.

Both are checked against WCAG 2.2 level AA when the settings are saved, and a colour that fails is refused with a sentence naming the pair, both
colours and the ratio. Every pair that is checked, and the minimum for each, is listed in `brand_contrast.py`; the backgrounds there are the
values in `ui/static/ui/css/base.css`, and a test keeps them equal. `accent_problems` and `primary_problems` below are the two entry points
the settings form calls.

A colour chosen for one theme must not leak into the other. The light values are written for `:root`, which the dark theme inherits, so when only a
light value is set the dark theme gets the shipped dark values written out (`SHIPPED`), and the dark theme keeps its own look.

This file has no Django in it, so the check can be used and tested on its own.
"""
import re

PAPER = {"light": "#FBFCFE", "dark": "#14121C"}  # --paper in base.css
CARD = {"light": "#FFFFFF", "dark": "#1F1C2C"}   # --card in base.css
WHITE, BLACK = "#FFFFFF", "#000000"
MINIMUM = 4.5
HEX = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
THEME_WORDS = {"light": "light theme", "dark": "dark theme"}
# What base.css gives when the office chooses nothing, as plain values (the variables resolved). A test reads base.css and checks every one.
SHIPPED = {
    "light": {"brand": "#D81B72", "brand_fg": "#FFFFFF", "brand_hover": "#B3105E", "accent": "#D81B72", "accent_ink": "#B3105E",
              "focus_ring": "0 0 0 3px rgba(216, 27, 114, 0.28)"},
    "dark": {"brand": "#D81B72", "brand_fg": "#FFFFFF", "brand_hover": "#B3105E", "accent": "#D81B72", "accent_ink": "#FF7DB8",
             "focus_ring": "0 0 0 3px rgba(255, 125, 184, 0.35)"},
}


def normalise(text):
    """`#RRGGBB` (capitals) from `#abc`, `abc`, `#AABBCC` or `aabbcc`. Raises ValueError for anything else, so nothing but a colour ever
    reaches the style sheet."""
    found = HEX.match((text or "").strip())
    if not found:
        raise ValueError("Write the colour as six letters and digits after a hash, for example #1B64C9.")
    digits = found.group(1).upper()
    if len(digits) == 3:
        digits = "".join(letter * 2 for letter in digits)
    return "#" + digits


def _channels(colour):
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def luminance(colour):
    """Relative luminance of `#RRGGBB`, 0 (black) to 1 (white), as defined by WCAG."""
    parts = []
    for value in _channels(colour):
        value /= 255
        parts.append(value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def ratio(first, second):
    """The contrast ratio of two `#RRGGBB` colours, 1.0 to 21.0 (the order does not matter)."""
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def button_text(fill):
    """`#FFFFFF` or `#000000`: the text colour that reads better on a button of this fill."""
    return WHITE if ratio(fill, WHITE) >= ratio(fill, BLACK) else BLACK


def _mix(colour, other, share):
    """`colour` moved `share` (0 to 1) of the way towards `other`, as `#RRGGBB`."""
    mixed = [round(a + (b - a) * share) for a, b in zip(_channels(colour), _channels(other))]
    return "#" + "".join(f"{value:02X}" for value in mixed)


def hover_fill(fill):
    """The button fill while the pointer is over it: a little darker under white text, a little lighter under black text."""
    return _mix(fill, BLACK if button_text(fill) == WHITE else WHITE, 0.14)


def primary_problems(colour, theme):
    """Sentences saying why this primary colour (the button fill) cannot be used in `theme`, or [] when it is fine. The button text is chosen as
    white or black; the pairs checked are the text on the fill and on the hover shade (4.5 to 1) and the fill against the page and the card
    (3 to 1). The list of pairs and the wording are in `brand_contrast.py`."""
    from . import brand_contrast

    return brand_contrast.primary_problems(colour, theme)


def accent_problems(colour, theme):
    """Sentences saying why this accent colour (links and the focus outline) cannot be used in `theme`, or [] when it is fine. It must read as text
    on the page, the card, the soft panels, a highlighted row and every tinted panel (4.5 to 1), and as the focus outline on the page and the card
    (3 to 1). The list of pairs and the wording are in `brand_contrast.py`."""
    from . import brand_contrast

    return brand_contrast.accent_problems(colour, theme)


def _primary_lines(colour):
    return [f"--brand: {colour};", f"--brand-fg: {button_text(colour)};", f"--brand-hover: {hover_fill(colour)};"]


def _accent_lines(colour):
    red, green, blue = _channels(colour)
    return [f"--accent: {colour};", f"--accent-ink: {colour};", f"--focus-ring: 0 0 0 3px rgba({red}, {green}, {blue}, 0.3);"]


def _shipped_primary_lines(theme):
    shipped = SHIPPED[theme]
    return [f"--brand: {shipped['brand']};", f"--brand-fg: {shipped['brand_fg']};", f"--brand-hover: {shipped['brand_hover']};"]


def _shipped_accent_lines(theme):
    shipped = SHIPPED[theme]
    return [f"--accent: {shipped['accent']};", f"--accent-ink: {shipped['accent_ink']};", f"--focus-ring: {shipped['focus_ring']};"]


def css(primary_light="", primary_dark="", accent_light="", accent_dark=""):
    """The CSS that applies the chosen colours, or "" when none is chosen. Values must already be `normalise`d. It only sets variables that
    `base.css` declares (`--brand`, `--brand-fg`, `--brand-hover`, `--accent`, `--accent-ink`, `--focus-ring`), light values first, then the dark
    ones, so a colour left empty keeps the shipped one. The light block is written for `:root`, which the dark theme inherits; so a role with a light
    value and no dark value gets the shipped dark values written into the dark block, and the light colour never shows up in the dark theme."""
    blocks = []
    for theme, selector, primary, accent, pin_primary, pin_accent in (
            ("light", ":root, .theme-light", primary_light, accent_light, False, False),
            ("dark", ':root[data-theme="dark"]', primary_dark, accent_dark, bool(primary_light) and not primary_dark, bool(accent_light) and not accent_dark)):
        lines = []
        if primary:
            lines += _primary_lines(primary)
        elif pin_primary:
            lines += _shipped_primary_lines(theme)
        if accent:
            lines += _accent_lines(accent)
        elif pin_accent:
            lines += _shipped_accent_lines(theme)
        if lines:
            blocks.append(selector + " { " + " ".join(lines) + " }")
    return "\n".join(blocks)
