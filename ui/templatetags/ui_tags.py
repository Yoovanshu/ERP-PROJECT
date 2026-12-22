"""Charts and decorative helpers. Loaded automatically (TEMPLATES "builtins").

Charts are plain HTML and SVG drawn on the server: no chart library to download,
readable by screen readers, and they print well.

    {% bars rows %}          rows: [{"label": "MBA (BA)", "value": 42, "display": "42", "tone": "marigold"}]
    {% columns rows unit="LPA" %}
    {% donut segments %}     segments: [{"label": "Present", "value": 80, "tone": "neem"}]
    {% sparkline values tone="sky" %}
    {% mosaic 6 8 %}         the timetable mosaic used on the home and sign-in pages
    {% thumb_img f.photo 56 alt="" %}   a person's public photo as a small cached WebP copy (core/thumbs.py), with size, srcset, lazy and async
"""
import math
import random

from django import template
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

register = template.Library()

TONE_HEX = {
    "sky": "#2E8BFF",
    "bougainvillea": "#D81B72",
    "marigold": "#FFA91F",
    "neem": "#1FA65A",
    "lilac": "#7C5CFF",
    "alert": "#E5484D",
    "ink": "#1F1B2D",
    "line": "#D9DCE8",
}


def _num(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


@register.inclusion_tag("ui/charts/bars.html")
def bars(rows, max_value=None, unit=""):
    rows = list(rows or [])
    top = _num(max_value) or max([_num(r.get("value")) for r in rows] + [1])
    items = []
    for row in rows:
        value = _num(row.get("value"))
        items.append({
            **row,
            "width": f"{max(0.0, min(100.0, value * 100.0 / top)) if top else 0:.1f}",
            "display": row.get("display", f"{value:g}{unit}"),
            "tone": row.get("tone", "sky"),
        })
    return {"rows": items}


@register.inclusion_tag("ui/charts/columns.html")
def columns(rows, unit="", height=180):
    rows = list(rows or [])
    top = max([_num(r.get("value")) for r in rows] + [1])
    items = [{
        **row,
        "height": f"{max(2.0, _num(row.get('value')) * 100.0 / top):.1f}",
        "display": row.get("display", f"{_num(row.get('value')):g}{unit}"),
        "tone": row.get("tone", "sky"),
    } for row in rows]
    return {"rows": items, "height": height}


@register.simple_tag
def donut(segments, size=132, stroke=16, label="", sub=""):
    """A ring chart. Segments share the circle in proportion to their values."""
    segments = [s for s in (segments or []) if _num(s.get("value")) > 0]
    total = sum(_num(s.get("value")) for s in segments) or 1
    radius = 15.9155  # circumference of 100 in a 36x36 box
    offset = 25.0  # start at 12 o'clock
    arcs = []
    for seg in segments:
        share = _num(seg["value"]) * 100.0 / total
        colour = TONE_HEX.get(seg.get("tone", "sky"), seg.get("tone", "#2E8BFF"))
        arcs.append(format_html(
            '<circle cx="18" cy="18" r="{}" fill="none" stroke="{}" stroke-width="{}" stroke-dasharray="{} {}" stroke-dashoffset="{}"><title>{}: {}</title></circle>',
            radius, colour, stroke / (size / 36.0), f"{share:.3f}", f"{100 - share:.3f}", f"{offset:.3f}",
            seg.get("label", ""), seg.get("display", seg["value"]),
        ))
        offset -= share
    legend = format_html_join(
        "", '<li><span class="dot" style="background:{}"></span>{}<span class="num muted">{}</span></li>',
        ((TONE_HEX.get(s.get("tone", "sky"), "#2E8BFF"), s.get("label", ""), s.get("display", s["value"])) for s in segments),
    )
    centre = format_html('<div class="donut__centre"><strong class="num">{}</strong><span>{}</span></div>', label, sub) if label else ""
    return format_html(
        '<div class="donut"><div class="donut__ring" style="width:{}px;height:{}px">'
        '<svg viewBox="0 0 36 36" role="img" aria-label="{}"><circle cx="18" cy="18" r="{}" fill="none" style="stroke:var(--wash-2)" stroke-width="{}"></circle>{}</svg>{}</div>'
        '<ul class="donut__legend" role="list">{}</ul></div>',
        size, size, sub or label or "Chart", radius, stroke / (size / 36.0), format_html_join("", "{}", ((arc,) for arc in arcs)), centre, legend,
    )


@register.simple_tag
def sparkline(values, tone="sky", width=120, height=36, lo=None, hi=None):
    """A small trend line. Give `lo` and `hi` to fix the scale (e.g. 50 and 100 for percentages)
    so a move from 92 to 100 does not look like a cliff."""
    points = [_num(v) for v in (values or []) if v is not None]
    if len(points) < 2:
        return ""
    lo = min(points) if lo is None else min(_num(lo), min(points))
    hi = max(points) if hi is None else max(_num(hi), max(points))
    span = (hi - lo) or 1
    step = width / (len(points) - 1)
    coords = [(i * step, height - 3 - (p - lo) * (height - 6) / span) for i, p in enumerate(points)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    area = f"0,{height} " + line + f" {width},{height}"
    colour = TONE_HEX.get(tone, tone)
    return format_html(
        '<svg class="spark" viewBox="0 0 {w} {h}" width="{w}" height="{h}" aria-hidden="true" preserveAspectRatio="none">'
        '<polygon points="{area}" fill="{c}" fill-opacity="0.12"></polygon>'
        '<polyline points="{line}" fill="none" stroke="{c}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke"></polyline></svg>',
        w=width, h=height, area=area, line=line, c=colour,
    )


@register.simple_tag
def mosaic(cols=6, rows=8, seed=1967, density=0.72):
    """A grid of programme-coloured tiles: the week's classes as a picture."""
    rng = random.Random(int(seed))
    tones = ["sky", "bougainvillea", "marigold", "neem", "lilac"]
    tiles = []
    for i in range(int(cols) * int(rows)):
        filled = rng.random() < float(density)
        tone = rng.choice(tones) if filled else ""
        delay = (i % int(cols)) * 40 + (i // int(cols)) * 55 + rng.randint(0, 120)
        tiles.append(format_html('<span class="tile{}" style="--d:{}ms"></span>', f" tone-{tone}" if tone else "", delay))
    return format_html('<div class="mosaic" style="--cols:{}" aria-hidden="true">{}</div>', cols, format_html_join("", "{}", ((tile,) for tile in tiles)))


@register.filter
def minus(value, arg):
    return _num(value) - _num(arg)


@register.filter
def times(value, arg):
    return _num(value) * _num(arg)


@register.filter
def ceil(value):
    return math.ceil(_num(value))


@register.simple_tag
def thumb_img(file, display=56, alt="", css_class="", priority=False):
    """The `<img>` of a person's public photo, drawn from small cached WebP copies (`core/thumbs.py`) instead of the upload itself.

        {% thumb_img f.photo 56 alt="" %}                              a face in a 56 pixel box, lazy
        {% thumb_img person.photo 120 alt="Photo of Dr. X" priority=True %}   the big photo at the top of a page: loads at once

    `display` is the size the picture is shown at, in CSS pixels. The tag gives `src` at that size and `srcset` at twice that size for sharp screens,
    `width` and `height` (so the page does not jump), `decoding="async"` and `loading="lazy"` (`priority=True` gives `loading="eager"` and
    `fetchpriority="high"` instead). When no thumbnail can be made the original's address is used, with the same attributes. An empty file gives nothing."""
    from core import thumbs

    one = thumbs.thumbnail(file, display)
    if not one.url:
        return ""
    srcset = ""
    if one.resized:
        two = thumbs.thumbnail(file, int(display) * 2)
        if two.resized and two.url != one.url:
            srcset = format_html(' srcset="{} 2x"', two.url)
    behaviour = mark_safe(' loading="eager" fetchpriority="high"' if priority else ' loading="lazy"')  # nosec B308 B703 - fixed text
    return format_html('<img src="{}"{} width="{}" height="{}" alt="{}"{}{} decoding="async">', one.url, srcset, int(display), int(display), alt,
                       format_html(' class="{}"', css_class) if css_class else "", behaviour)
