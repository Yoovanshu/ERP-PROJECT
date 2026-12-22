"""Videos and photo galleries: the tables behind the video and gallery slots.

- `VideoClip` is a Wagtail snippet ("Videos" in the website editor). A clip is either an uploaded MP4 or WebM file or a YouTube or Vimeo link, with a
  title, a poster picture and, for an uploaded file, an optional WebVTT captions file. A clip is chosen in the `VideoBlock` of any page body and in the
  "Home page video" slot of Settings, Brand and media, so one clip can be used in many places.
- `GalleryItem` is one photo in the "Home page gallery" slot (an ordered list on `BrandSettings`, up to 24, alt text required for each).

The rules for a file or a link are in `media_checks.py`; the values the templates read are made in `media_services.py`. Both tables hold no person
(`personal.py`), but a picture or video can show people, so the help texts say: only publish pictures of people who have agreed.
"""
from django.core.exceptions import ValidationError
from django.db import models
from modelcluster.fields import ParentalKey
from wagtail.admin.panels import FieldPanel, MultiFieldPanel
from wagtail.models import Orderable

from core import audit

from . import media_checks

GALLERY_LIMIT = 24
PEOPLE_WARNING = "Only publish pictures of people who have agreed. If you are unsure, ask the data protection contact first."


class VideoClip(models.Model):
    """One video: an uploaded file or a YouTube or Vimeo link, with a title, a poster and (for a file) captions. See the module docstring."""

    title = models.CharField(max_length=120, help_text="A short title that says what the video is, for example \"Welcome to the department\". "
                             "Screen readers read it, so it is required.")
    file = models.FileField(upload_to="website/videos/", blank=True, validators=[media_checks.video_file_problem], verbose_name="Video file",
                            help_text="An MP4 or WebM file. Leave empty when you use a YouTube or Vimeo link.")
    link = models.URLField(max_length=300, blank=True, verbose_name="YouTube or Vimeo link",
                           help_text="The address of the video on YouTube or Vimeo. Leave empty when you upload a file. Nothing is loaded from "
                                     "YouTube or Vimeo until a visitor presses play.")
    poster = models.ForeignKey("wagtailimages.Image", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="Poster picture",
                               help_text="The picture shown before the video plays, 1280 by 720 pixels (16 to 9). Required for a YouTube or Vimeo link, "
                                         "recommended for a file. " + PEOPLE_WARNING)
    captions = models.FileField(upload_to="website/captions/", blank=True, validators=[media_checks.captions_problem], verbose_name="Captions file",
                                help_text="An optional WebVTT file (ends in .vtt) with the words spoken. Strongly recommended for an uploaded video: "
                                          "many people watch without sound. YouTube and Vimeo bring their own captions.")
    updated_at = models.DateTimeField(auto_now=True)

    panels = [
        FieldPanel("title"),
        MultiFieldPanel([FieldPanel("file"), FieldPanel("link")], heading="The video: upload a file or paste a link, not both"),
        FieldPanel("poster"),
        FieldPanel("captions"),
    ]

    class Meta:
        ordering = ["title"]
        verbose_name = "video"

    def __str__(self):
        return f"{self.title} ({self.kind_label})"

    @property
    def kind_label(self):
        if self.file:
            return "uploaded file"
        embed = media_checks.parse_embed(self.link)
        return media_checks.PROVIDER_NAMES[embed.provider] if embed else "no video yet"

    @property
    def captions_note(self):
        """Shown in the list of videos: whether an uploaded video has captions (a link brings its own)."""
        if not self.file:
            return "Brought by the video site"
        return "Yes" if self.captions else "Missing: add a captions file"

    def clean(self):
        """A clip needs exactly one source. A link must be a real YouTube or Vimeo address (it is saved in its plain form), an embedded video needs a
        poster, and captions belong to uploaded files only. Each problem names its field."""
        super().clean()
        errors = {}
        link = (self.link or "").strip()
        if self.file and link:
            errors["link"] = "Use either a file or a link, not both. Clear one of them."
        elif not self.file and not link:
            errors["file"] = "Add a video file, or paste a YouTube or Vimeo link."
        elif link:
            embed = media_checks.parse_embed(link)
            if embed is None:
                errors["link"] = media_checks.EMBED_PROBLEM
            else:
                self.link = embed.watch_url
                if not self.poster_id:
                    errors["poster"] = "Choose a poster picture. A YouTube or Vimeo video shows it until the visitor presses play, and nothing is loaded from them before."
                if self.captions:
                    errors["captions"] = "A captions file works for an uploaded video only. A YouTube or Vimeo video brings its own captions."
        if errors:
            raise ValidationError(errors)

    def snapshot(self):
        """What the audit log compares: the title, the link, the file names and the poster number. No personal data."""
        return {"title": self.title, "link": self.link, "file": self.file.name if self.file else "", "captions": self.captions.name if self.captions else "",
                "poster_id": self.poster_id}

    def save(self, *args, **kwargs):
        """Save, then write the audit row: "create" the first time, "update" with the before and after values of what changed. Saving with no change writes nothing."""
        stored = type(self).objects.filter(pk=self.pk).first() if self.pk else None
        before = stored.snapshot() if stored else None
        super().save(*args, **kwargs)
        changes = audit.diff(before or {}, self.snapshot())
        names = sorted(changes["after"] or changes["before"])
        if before is None or names:
            audit.log("create" if before is None else "update", self, summary=f"Video \"{self.title}\" " + ("created" if before is None else "changed")
                      + (": " + ", ".join(names) if names else ""), changes=changes)


class GalleryItem(Orderable):
    """One photo in the home page gallery. The office orders them by dragging; alt text is required for every photo, the caption is optional."""

    brand = ParentalKey("website.BrandSettings", on_delete=models.CASCADE, related_name="gallery_items")
    image = models.ForeignKey("wagtailimages.Image", on_delete=models.PROTECT, related_name="+",
                              help_text="JPEG, PNG or WebP, at least 1200 pixels wide. " + PEOPLE_WARNING)
    alt = models.CharField(max_length=160, verbose_name="Alt text", help_text="One sentence saying what the photo shows. Required.")
    caption = models.CharField(max_length=200, blank=True, help_text="Optional. Shown under the photo and in the large view.")

    panels = [FieldPanel("image"), FieldPanel("alt"), FieldPanel("caption")]

    class Meta(Orderable.Meta):
        verbose_name = "gallery photo"

    def __str__(self):
        return self.alt
