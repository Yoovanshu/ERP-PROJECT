"""Videos, photo galleries and section banners turned into things a template can show.

Every function answers with a ready value or None for an empty slot, and never raises: a missing or damaged file, a deleted picture, a bad link
all count as an empty slot. A template then shows the real thing, or (to website editors only) a placeholder, or nothing (to visitors).

Picture sizes (Wagtail renditions, all WebP):

| Slot | Rendition |
|---|---|
| video poster | `fill-1280x720|format-webp` and `fill-640x360|format-webp` (a `srcset`) |
| gallery thumbnail | `fill-480x320|format-webp` |
| gallery large view | `max-1600x1600|format-webp` |
| section banner | `fill-800x200|format-webp` and `fill-1600x400|format-webp` (a `srcset`) |
| picture in a page body (the Image block) | `width-480|format-webp`, `width-960|format-webp` and `width-1400|format-webp` (a `srcset`; a picture narrower than a width is not enlarged, so repeated widths are dropped) |

`MediaSlots` is mixed into `brand_services.Brand`, so a template reads `brand.home_video`, `brand.home_gallery` and `brand.page_banner`.
"""
import logging
from collections import namedtuple
from functools import cached_property

from django.templatetags.static import static

from . import banner_models, media_checks
from .banners import BANNER_SIZE, SECTIONS, section_for_path

logger = logging.getLogger("fcb.brand")

GALLERY_LIMIT = 24
DEFAULT_POSTER = "website/img/video-poster.svg"

Poster = namedtuple("Poster", "src srcset width height")
VideoView = namedtuple("VideoView", "kind title src mime poster captions provider provider_name video_id extra watch_url")
GalleryPhoto = namedtuple("GalleryPhoto", "thumb width height full full_width full_height alt caption")
GalleryView = namedtuple("GalleryView", "title photos")
BannerView = namedtuple("BannerView", "src srcset width height alt")
BodyImage = namedtuple("BodyImage", "src srcset width height alt")
BODY_IMAGE_WIDTHS = (480, 960, 1400)
PageBanner = namedtuple("PageBanner", "section image")


def rendition(image, spec):
    """The Wagtail rendition of `image` (made on first use, then kept), or None when there is no picture or its file cannot be read."""
    if image is None:
        return None
    try:
        return image.get_rendition(spec)
    except Exception:  # noqa: BLE001 - a missing or damaged file must not break the page
        logger.warning("Picture %s could not be made (%s)", getattr(image, "pk", None), spec)
        return None


def file_ok(field_file):
    """True when an uploaded file is set and is on disk. A file that was deleted or cannot be read counts as not there."""
    try:
        return bool(field_file) and field_file.storage.exists(field_file.name)
    except Exception:  # noqa: BLE001
        return False


def _poster(image):
    """The poster of a video: the chosen picture, or the shipped default poster when there is none or its file is gone."""
    small, large = rendition(image, "fill-640x360|format-webp"), rendition(image, "fill-1280x720|format-webp")
    if small and large:
        return Poster(large.url, f"{small.url} 640w, {large.url} 1280w", large.width, large.height)
    return Poster(static(DEFAULT_POSTER), "", 1280, 720)


def video_ready(clip):
    """True when a clip can be shown: an uploaded file that is on disk, or a link that is a real YouTube or Vimeo address. Reads no picture."""
    if clip is None:
        return False
    return file_ok(clip.file) if clip.file else media_checks.parse_embed(clip.link) is not None


def video_view(clip):
    """What the video template shows for a `VideoClip`, or None when the clip is missing, its file is gone or its link is not YouTube or Vimeo.
    `kind` is "file" (a player with controls, no autoplay) or "embed" (a poster and a play button; the player is loaded only after a click)."""
    try:
        if not video_ready(clip):
            return None
        poster = _poster(clip.poster)
        if clip.file:
            mime = "video/webm" if clip.file.name.lower().endswith(".webm") else "video/mp4"
            captions = clip.captions.url if file_ok(clip.captions) else ""
            return VideoView("file", clip.title, clip.file.url, mime, poster, captions, "", "", "", "", "")
        embed = media_checks.parse_embed(clip.link)
        return VideoView("embed", clip.title, "", "", poster, "", embed.provider, media_checks.PROVIDER_NAMES[embed.provider], embed.video_id, embed.extra, embed.watch_url)
    except Exception:  # noqa: BLE001 - a broken clip must never break the page
        logger.warning("Video %s could not be shown", getattr(clip, "pk", None), exc_info=True)
        return None


def _photo(image, alt, caption):
    thumb, full = rendition(image, "fill-480x320|format-webp"), rendition(image, "max-1600x1600|format-webp")
    if not (thumb and full):
        return None
    return GalleryPhoto(thumb.url, thumb.width, thumb.height, full.url, full.width, full.height, alt or "", caption or "")


def gallery_view(title, items):
    """A `GalleryView` from `items`, pairs of (picture, alt text, caption), in order. A photo whose picture is missing or unreadable is left out;
    no photo left gives None. At most 24 photos."""
    photos = [photo for photo in (_photo(*item) for item in items) if photo][:GALLERY_LIMIT]
    return GalleryView(title or "", photos) if photos else None


def gallery_from_block(value):
    """The `GalleryView` of a GalleryBlock value (a stream block's data), or None when it holds no usable photo."""
    try:
        items = [(row.get("image"), row.get("alt"), row.get("caption")) for row in (value.get("photos") or [])]
        return gallery_view(value.get("title"), items)
    except Exception:  # noqa: BLE001
        logger.warning("A gallery could not be shown", exc_info=True)
        return None


def body_image_view(image, alt):
    """The `BodyImage` of an Image block: the largest WebP rendition as `src`, every size in a `srcset`, and the size of the largest so the page
    keeps room for it. None when the block has no picture or no rendition could be made (a missing or unreadable file)."""
    try:
        found = {}
        for width in BODY_IMAGE_WIDTHS:
            made = rendition(image, f"width-{width}|format-webp")
            if made is not None:
                found.setdefault(made.width, made)  # a small picture is not enlarged: the same rendition comes back for every width
        if not found:
            return None
        ordered = [found[w] for w in sorted(found)]
        largest = ordered[-1]
        return BodyImage(largest.url, ", ".join(f"{item.url} {item.width}w" for item in ordered), largest.width, largest.height, alt or "")
    except Exception:  # noqa: BLE001 - a broken picture must never break the page
        logger.warning("A picture in a page body could not be shown", exc_info=True)
        return None


def banner_view(row, section):
    """The `BannerView` of a section's slot on the brand row, or None when the slot is empty or its picture cannot be made."""
    image = getattr(row, banner_models.banner_field(section.key), None)
    small, large = rendition(image, "fill-800x200|format-webp"), rendition(image, "fill-1600x400|format-webp")
    if not (small and large):
        return None
    return BannerView(large.url, f"{small.url} 800w, {large.url} 1600w", large.width, large.height, getattr(row, banner_models.banner_alt_field(section.key)))


def banner_placeholder(section):
    """The words an editor sees in an empty banner slot: (title, size)."""
    width, height = BANNER_SIZE
    return (f"Banner for {section.label}: a wide picture goes here",
            f"It shows above the heading of {section.where[0].lower() + section.where[1:]}. {width} by {height} pixels, JPEG, PNG or WebP. Alt text is required.")


class MediaSlots:
    """The video, gallery and banner slots of the brand row. Mixed into `brand_services.Brand` (it supplies `row` and `request`)."""

    @cached_property
    def home_video(self):
        """The "Home page video" slot as a `VideoView`, or None when empty or unusable."""
        return video_view(self.row.home_video) if self.row.home_video_id else None

    @cached_property
    def home_gallery(self):
        """The "Home page gallery" slot as a `GalleryView` in the office's order, or None when it has no usable photo."""
        if not self.row.pk:
            return None
        items = self.row.gallery_items.select_related("image").order_by("sort_order")
        return gallery_view(self.row.home_gallery_heading, ((item.image, item.alt, item.caption) for item in items))

    @cached_property
    def page_banner(self):
        """`PageBanner(section, image)` for the page being shown: its section and the banner of that section (None when the slot is empty). The whole
        value is None for the home page and when there is no request (a PDF or an email)."""
        path = getattr(self.request, "path", None)
        if not path or path == "/":
            return None
        section = section_for_path(path)
        return PageBanner(section, banner_view(self.row, section))

    @cached_property
    def banner_note(self):
        """The title and size note for the placeholder of the current page's empty banner slot, or None."""
        banner = self.page_banner
        return banner_placeholder(banner.section) if banner and not banner.image else None

    def media_unset(self):
        """Names of the media slots that are still empty, in a fixed order: the home page video, the home page gallery, and the section banners
        ("section banners" when none is set; their names when one to three are empty; a count otherwise). Reads only the loaded row."""
        row = self.row
        names = []
        if not video_ready(row.home_video if row.home_video_id else None):
            names.append("home page video")
        has_gallery = getattr(row, "has_gallery", None)
        if has_gallery is None:
            has_gallery = bool(row.pk and row.gallery_items.exists())
        if not has_gallery:
            names.append("home page gallery")
        empty = [s for s in SECTIONS if not getattr(row, banner_models.banner_field(s.key) + "_id")]
        if len(empty) == len(SECTIONS):
            names.append("section banners")
        elif 0 < len(empty) <= 3:
            names += [f"{s.label.lower()} banner" for s in empty]
        elif empty:
            names.append(f"{len(empty)} of {len(SECTIONS)} section banners")
        return names
