"""Brand and media: the named slots the office fills in /cms/ under Settings, Brand and media.

One row per Wagtail site (this deployment has one site). Every slot is empty to begin with, and an empty slot means "use the shipped
default" (the five-petal mark, the shipped fonts and colours) or, for the home page pictures, "show nothing to visitors and a placeholder
to editors". What each slot is for, its size and what happens when it is empty: `brand/README.md`.

Rules that live here because they are about the data itself: a colour must be a hex value and pass the contrast check, a font must be a
real WOFF2 file, a picture on the home page, in the gallery or in a section banner must have alt text. The logic that turns the slots into web addresses, CSS and audit rows is in
`brand_services.py`; Wagtail picture renditions and the places the slots show are described in `modules/website/README.md`.

It also holds the home page video (a `VideoClip` from `media_models.py`), the home page gallery (`GalleryItem`, up to 24 photos) and one
banner slot for every public section (`banner_models.BannerSlots`, the list is `banners.SECTIONS`).
"""
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from modelcluster.fields import ParentalKey
from modelcluster.models import ClusterableModel
from wagtail.admin.panels import FieldPanel, InlinePanel, MultiFieldPanel, ObjectList, TabbedInterface
from wagtail.contrib.settings.models import BaseSiteSetting, register_setting
from wagtail.models import Orderable

from . import brand_colours
from .banner_models import BannerSlots, banner_panels, missing_alt
from .media_models import GALLERY_LIMIT, PEOPLE_WARNING

MAX_FONT_BYTES = 1_500_000
PHOTO_LIMIT = 12


def woff2_problem(upload):
    """Validator for a font upload: a real WOFF2 file (it starts with the letters wOF2) of at most 1.5 MB. A file that was saved earlier is not read again."""
    if getattr(upload, "_committed", True):
        return
    if upload.size > MAX_FONT_BYTES:
        raise ValidationError("This font file is larger than 1.5 MB. Use a WOFF2 file with only the letters you need.")
    upload.seek(0)
    start = upload.read(4)
    upload.seek(0)
    if start != b"wOF2":
        raise ValidationError("This is not a WOFF2 font. Convert the font to WOFF2 first (the guide explains how) and upload that file.")


def _image(label, help_text):
    """A slot that holds one picture from the Wagtail image library. Clearing it never deletes the picture."""
    return models.ForeignKey("wagtailimages.Image", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                             verbose_name=label, help_text=help_text)


def _colour(label, help_text):
    return models.CharField(max_length=7, blank=True, verbose_name=label, help_text=help_text + " Leave empty to keep the shipped colour.")


@register_setting(icon="image")
class BrandSettings(BannerSlots, ClusterableModel, BaseSiteSetting):
    """Logos, colours, fonts and home page pictures. See the module docstring."""

    logo_header = _image("Header logo", "Top of every public page and the portals. A mark or a short wordmark, PNG or WebP with a transparent background, about 400 by 120 pixels.")
    logo_footer = _image("Footer logo", "Bottom of every public page. Same kind of file as the header logo.")
    logo_signin = _image("Sign-in page logo", "Left side of the sign-in pages. Same kind of file as the header logo.")
    favicon = _image("Browser icon", "The small icon in the browser tab and on a phone home screen. Square, PNG or WebP, at least 180 by 180 pixels.")
    logo_letterhead = _image("Letterhead logo", "Top of every certificate and letter PDF. PNG or WebP, about 600 by 200 pixels, readable on white paper.")
    logo_email = _image("Email logo", "Top of HTML emails. PNG or WebP, about 480 by 160 pixels, readable on white. Plain-text emails never show it.")
    social_preview = _image("Social preview picture", "The picture shown when a public page is shared in chat or on social media. JPEG, PNG or WebP, 1200 by 630 pixels.")

    primary_light = _colour("Primary colour, light theme", "The main buttons, for example #D81B72.")
    primary_dark = _colour("Primary colour, dark theme", "The main buttons in the dark theme.")
    accent_light = _colour("Accent colour, light theme", "Links and the keyboard focus ring. It is text, so it must be dark enough on white: for example #B3105E.")
    accent_dark = _colour("Accent colour, dark theme", "Links in the dark theme. It must be light enough on a dark page: for example #FF7DB8.")

    heading_font = models.FileField(upload_to="brand/fonts/", blank=True, validators=[FileExtensionValidator(["woff2"]), woff2_problem],
                                    verbose_name="Heading font", help_text="A WOFF2 file, 1.5 MB at most. Leave empty to keep Bricolage Grotesque.")
    body_font = models.FileField(upload_to="brand/fonts/", blank=True, validators=[FileExtensionValidator(["woff2"]), woff2_problem],
                                 verbose_name="Body font", help_text="A WOFF2 file, 1.5 MB at most. Leave empty to keep Instrument Sans.")

    hero_image = _image("Hero picture", "A wide picture under the home page opening. JPEG, PNG or WebP, 1600 by 700 pixels. Alt text is required.")
    hero_alt = models.CharField(max_length=160, blank=True, verbose_name="Hero picture alt text",
                                help_text="One sentence saying what the picture shows, for people who cannot see it. Required when there is a picture.")
    strip_enabled = models.BooleanField(default=True, verbose_name="Show the photo strip",
                                        help_text="Untick to hide the strip of photos on the home page. Your photos are kept.")
    home_video = models.ForeignKey("website.VideoClip", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="Home page video",
                                   help_text="A video for the home page, between the department in figures and the portal. Choose a video from Videos. To add a new one "
                                             "first, open Snippets, then Videos, then Add video: an uploaded MP4 or WebM file, or a YouTube or Vimeo link. "
                                             "Leave empty to show nothing.")
    home_video_heading = models.CharField(max_length=80, blank=True, verbose_name="Video heading",
                                          help_text="The heading above the video. Leave empty for \"The department on video\".")
    home_gallery_heading = models.CharField(max_length=80, blank=True, verbose_name="Gallery heading",
                                            help_text="The heading above the photo gallery. Leave empty for \"The department in pictures\".")
    updated_at = models.DateTimeField(auto_now=True)

    edit_handler = TabbedInterface([
        ObjectList([MultiFieldPanel([FieldPanel(n) for n in ("logo_header", "logo_footer", "logo_signin", "favicon")], heading="On the website"),
                    MultiFieldPanel([FieldPanel(n) for n in ("logo_letterhead", "logo_email", "social_preview")], heading="PDFs, email and sharing")],
                   heading="Logos"),
        ObjectList([FieldPanel(n) for n in ("primary_light", "primary_dark", "accent_light", "accent_dark")], heading="Colours"),
        ObjectList([FieldPanel("heading_font"), FieldPanel("body_font")], heading="Fonts"),
        ObjectList([MultiFieldPanel([FieldPanel("hero_image"), FieldPanel("hero_alt")], heading="Hero picture"),
                    MultiFieldPanel([FieldPanel("strip_enabled"), InlinePanel("strip_items", label="Photo", max_num=PHOTO_LIMIT)],
                                    heading="Photo strip, in the order shown")],
                   heading="Home page pictures"),
        ObjectList([MultiFieldPanel([FieldPanel("home_video_heading"), FieldPanel("home_video")], heading="Home page video", help_text=PEOPLE_WARNING),
                    MultiFieldPanel([FieldPanel("home_gallery_heading"), InlinePanel("gallery_items", label="Photo", max_num=GALLERY_LIMIT)],
                                    heading="Home page gallery, in the order shown", help_text=PEOPLE_WARNING)],
                   heading="Video and gallery"),
        ObjectList(banner_panels(), heading="Section banners", help_text="One picture for the top of every section of the public site. " + PEOPLE_WARNING),
    ])

    class Meta:
        verbose_name = "brand and media"
        verbose_name_plural = "brand and media"

    def __str__(self):
        return "Brand and media"

    def clean(self):
        """Check every colour (hex form, then contrast in its theme) and require alt text for the hero picture and every banner. Each problem names its field."""
        super().clean()
        errors = {}
        for name, check in (("primary_light", brand_colours.primary_problems), ("primary_dark", brand_colours.primary_problems),
                            ("accent_light", brand_colours.accent_problems), ("accent_dark", brand_colours.accent_problems)):
            value = getattr(self, name)
            if not (value or "").strip():
                setattr(self, name, "")
                continue
            try:
                value = brand_colours.normalise(value)
            except ValueError as problem:
                errors[name] = str(problem)
                continue
            setattr(self, name, value)
            found = check(value, name.rsplit("_", 1)[1])
            if found:
                errors[name] = " ".join(found)
        if self.hero_image_id and not (self.hero_alt or "").strip():
            errors["hero_alt"] = "Describe the hero picture in one sentence. Alt text is required so that everyone can follow the page."
        errors.update(missing_alt(self))
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        """Save, then write the audit row (what changed, who changed it). The comparison is made by `brand_services`."""
        from . import brand_services

        before = brand_services.snapshot_saved(self.pk)
        super().save(*args, **kwargs)
        brand_services.record_change(self, before)


class PhotoStripItem(Orderable):
    """One photo in the home page strip. The office orders them by dragging; alt text is required for every photo."""

    brand = ParentalKey(BrandSettings, on_delete=models.CASCADE, related_name="strip_items")
    image = models.ForeignKey("wagtailimages.Image", on_delete=models.PROTECT, related_name="+",
                              help_text="JPEG, PNG or WebP, 3 to 2 landscape, at least 480 by 320 pixels.")
    alt = models.CharField(max_length=160, verbose_name="Alt text", help_text="One sentence saying what the photo shows. Required.")

    panels = [FieldPanel("image"), FieldPanel("alt")]

    class Meta(Orderable.Meta):
        verbose_name = "strip photo"

    def __str__(self):
        return self.alt
