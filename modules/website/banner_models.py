"""The banner slots as table columns: for every section in `banners.SECTIONS`, a picture (`banner_<key>`) and its alt text (`banner_<key>_alt`).

`BannerSlots` is an abstract base that `brand_models.BrandSettings` inherits, so the columns sit in the one Brand and media table and the settings page
shows them in one tab. The fields are made from the list in a loop so that the list stays the only place a section is named; the migration that adds
them is written out in full (`migrations/0005_media_slots.py`) like any other. Alt text is required whenever there is a picture
(`BrandSettings.clean` checks it with `missing_alt`).
"""
from django.db import models
from wagtail.admin.panels import FieldPanel, MultiFieldPanel

from .banners import BANNER_HELP, SECTIONS


def banner_field(key):
    return f"banner_{key}"


def banner_alt_field(key):
    return f"banner_{key}_alt"


def _fields():
    fields = {"__module__": __name__, "Meta": type("Meta", (), {"abstract": True}), "__doc__": "Banner picture and alt text for each section."}
    for section in SECTIONS:
        fields[banner_field(section.key)] = models.ForeignKey(
            "wagtailimages.Image", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
            verbose_name=f"{section.label} banner", help_text=f"{section.where}. {BANNER_HELP}")
        fields[banner_alt_field(section.key)] = models.CharField(
            max_length=160, blank=True, verbose_name=f"{section.label} banner alt text",
            help_text="One sentence saying what the picture shows, for people who cannot see it. Required when there is a picture.")
    return fields


BannerSlots = type("BannerSlots", (models.Model,), _fields())


def banner_panels():
    """One box per section in the settings page: the picture, then its alt text."""
    return [MultiFieldPanel([FieldPanel(banner_field(s.key)), FieldPanel(banner_alt_field(s.key))], heading=s.label) for s in SECTIONS]


def missing_alt(row):
    """{field name: message} for each banner that has a picture but no alt text."""
    return {banner_alt_field(s.key): f"Describe the {s.label.lower()} banner in one sentence. Alt text is required so that everyone can follow the page."
            for s in SECTIONS if getattr(row, banner_field(s.key) + "_id") and not (getattr(row, banner_alt_field(s.key)) or "").strip()}
