"""Brand slots turned into things a page, a PDF or an email can use: picture renditions and the style block (the audit row is in `brand_audit.py`).

`Brand` is what templates see as `brand` (made once per request by `context_processors.brand`, and only queried when a template asks).
Every property answers with a ready value or None/"" for an empty slot, so no template needs to know about the database. A picture whose
file is missing from disk counts as empty: a broken upload must never break a page.

Picture sizes (Wagtail renditions, all WebP for the website; PNG for PDFs and email because those readers do not all show WebP; JPEG for
the social preview because chat apps read it best):

| Slot | Rendition |
|---|---|
| header, footer, sign-in logo | `max-400x120|format-webp` |
| browser icon, phone icon | `fill-64x64|format-png`, `fill-180x180|format-png` |
| letterhead logo | `max-600x200|format-png`, written into the PDF as a `data:` address |
| email logo | `max-480x160|format-png`, as a full web address |
| social preview | `fill-1200x630|format-jpeg` |
| hero picture | `fill-800x350` and `fill-1600x700`, both `format-webp` (a `srcset`) |
| strip photo | `fill-480x320|format-webp` |

The video, gallery and banner slots are made in `media_services.py` (`MediaSlots`, mixed into `Brand`); the audit row
is in `brand_audit.py` (`snapshot`, `snapshot_saved` and `record_change` are re-exported here).
"""
import base64
import logging
from collections import namedtuple
from functools import cached_property
from urllib.parse import urljoin

from django.conf import settings
from django.db.models import Exists, OuterRef
from django.urls import NoReverseMatch, reverse

from . import brand_colours
from .brand_audit import record_change, snapshot, snapshot_saved  # noqa: F401  re-exported: the audit row lives in brand_audit.py
from .media_services import MediaSlots, rendition

logger = logging.getLogger("fcb.brand")

Logo = namedtuple("Logo", "url width height")
Hero = namedtuple("Hero", "src srcset width height alt")
Photo = namedtuple("Photo", "src width height alt hidden", defaults=(False,))

LOGO_SPEC = "max-400x120|format-webp"
MIN_RUN = 8
SEEN_DEFAULTS = ("header logo", "footer logo", "sign-in logo")  # these show their default mark in place, so the note sits beside the mark
FALLBACK_HEADING = '"Bricolage", "Instrument Sans", ui-sans-serif, system-ui, -apple-system, sans-serif'
FALLBACK_BODY = '"Instrument Sans", ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif'


def can_edit_brand(user):
    """True for a signed-in website editor or super admin: the only people who see a placeholder in an empty slot, and who may change the brand."""
    return bool(user is not None and getattr(user, "is_authenticated", False) and (user.is_superuser or user.has_role("website_editor", "super_admin")))


def load_row():
    """The brand settings of the default site, or an unsaved row of empty slots when the office has not saved any yet (reading never writes)."""
    from .models import BrandSettings, GalleryItem

    images = ("logo_header", "logo_footer", "logo_signin", "favicon", "logo_letterhead", "logo_email", "social_preview", "hero_image", "home_video")
    has_gallery = Exists(GalleryItem.objects.filter(brand=OuterRef("pk")))  # one column instead of a query, so the list of empty slots costs none
    queryset = BrandSettings.objects.select_related(*images).annotate(has_gallery=has_gallery)
    return queryset.filter(site__is_default_site=True).first() or queryset.first() or BrandSettings()


def _unset(plural, *parts):
    """Names of the unset slots in a family. `parts` are (value, name) pairs: all unset gives [plural] ("colours"), some unset gives their names."""
    missing = [name for value, name in parts if not value]
    return [plural] if len(missing) == len(parts) else missing


class Brand(MediaSlots):
    """The brand slots for one request (or for a PDF or email, with no user)."""

    def __init__(self, row=None, user=None, request=None):
        self.row = row if row is not None else load_row()
        self.user = user
        self.request = request

    # --- who and where ---------------------------------------------------------------------------------------------

    @cached_property
    def can_edit(self):
        return can_edit_brand(self.user)

    @cached_property
    def edit_url(self):
        """The address of the Brand and media page in /cms/ (only worth showing to people who can edit it)."""
        try:
            return reverse("wagtailsettings:edit", args=["website", "brandsettings", self.row.site_id]) if self.row.site_id else reverse("wagtailsettings:index")
        except NoReverseMatch:
            return "/cms/settings/"

    # --- pictures --------------------------------------------------------------------------------------------------

    _rendition = staticmethod(rendition)  # the Wagtail rendition of a picture, or None when it cannot be made (media_services.py)

    def _logo(self, image, spec=LOGO_SPEC):
        found = self._rendition(image, spec)
        return Logo(found.url, found.width, found.height) if found else None

    @cached_property
    def header_logo(self):
        return self._logo(self.row.logo_header)

    @cached_property
    def footer_logo(self):
        return self._logo(self.row.logo_footer)

    @cached_property
    def signin_logo(self):
        return self._logo(self.row.logo_signin)

    @cached_property
    def favicon_url(self):
        found = self._rendition(self.row.favicon, "fill-64x64|format-png")
        return found.url if found else ""

    @cached_property
    def apple_icon_url(self):
        found = self._rendition(self.row.favicon, "fill-180x180|format-png")
        return found.url if found else ""

    @cached_property
    def og_image(self):
        """The social preview as a Logo-like tuple with a full web address (chat apps cannot read a relative one), or None."""
        found = self._rendition(self.row.social_preview, "fill-1200x630|format-jpeg")
        return Logo(self.absolute(found.url), found.width, found.height) if found else None

    @cached_property
    def hero(self):
        small = self._rendition(self.row.hero_image, "fill-800x350|format-webp")
        large = self._rendition(self.row.hero_image, "fill-1600x700|format-webp")
        if not (small and large):
            return None
        return Hero(large.url, f"{small.url} 800w, {large.url} 1600w", large.width, large.height, self.row.hero_alt)

    @cached_property
    def strip(self):
        """The strip photos in the office's order (an empty list when the strip is switched off or has no photos)."""
        if not self.row.strip_enabled or not self.row.pk:
            return []
        photos = []
        for item in self.row.strip_items.select_related("image").order_by("sort_order"):
            found = self._rendition(item.image, "fill-480x320|format-webp")
            if found:
                photos.append(Photo(found.url, found.width, found.height, item.alt))
        return photos

    @cached_property
    def strip_run(self):
        """The strip photos repeated until there are at least eight, so the moving strip always fills a wide screen. Only the first full set
        is read by a screen reader: the repeats come back with `hidden` set."""
        photos = self.strip
        if not photos:
            return []
        run = list(photos)
        while len(run) < MIN_RUN:
            run += [photo._replace(hidden=True) for photo in photos]
        return run

    # --- slots still on the default (shown to editors only) -----------------------------------------------------

    def _filled(self, image):
        """True when a picture slot holds a picture whose file is on disk. The row is loaded with its pictures, so this costs no query."""
        try:
            return image is not None and image.file.storage.exists(image.file.name)
        except Exception:  # noqa: BLE001 - an unreadable file counts as an empty slot, like everywhere else in this class
            return False

    @cached_property
    def defaults_in_use(self):
        """Names of the slots that are still on their shipped default or still empty, in a fixed order, for example ["header logo", "browser icon",
        "colours", "fonts", "home page video", "section banners"]. Logos are named one by one; when no colour is set the one name is "colours", and
        when no font is set it is "fonts". The video, gallery and banner slots come last (`MediaSlots.media_unset`). A picture whose file is missing
        counts as unset. Reads only the loaded row (no query of its own); visitors never see the result."""
        row = self.row
        names = [name for name, logo in zip(SEEN_DEFAULTS, (self.header_logo, self.footer_logo, self.signin_logo)) if not logo]
        names += [name for name, image in (("browser icon", row.favicon), ("letterhead logo", row.logo_letterhead), ("email logo", row.logo_email),
                                           ("social preview", row.social_preview)) if not self._filled(image)]
        names += _unset("colours", (row.primary_light or row.primary_dark, "primary colour"), (row.accent_light or row.accent_dark, "accent colour"))
        names += _unset("fonts", (row.heading_font, "heading font"), (row.body_font, "body font"))
        return names + self.media_unset()

    @cached_property
    def defaults_unseen(self):
        """The part of `defaults_in_use` that has no visible place on a page (no logo mark), which the one note above the footer lists."""
        return [name for name in self.defaults_in_use if name not in SEEN_DEFAULTS]

    # --- the style block -------------------------------------------------------------------------------------------

    @cached_property
    def css(self):
        """The CSS for the colours and fonts the office chose, or "" when it chose none. Built only from checked hex values and from
        the addresses of uploaded font files, so it is safe to print inside a style element (which carries the request's nonce)."""
        row = self.row
        parts = [brand_colours.css(row.primary_light, row.primary_dark, row.accent_light, row.accent_dark)]
        for field, family, variable, fallback in ((row.heading_font, "Brand heading", "--font-display", FALLBACK_HEADING),
                                                  (row.body_font, "Brand body", "--font-text", FALLBACK_BODY)):
            if field:
                address = field.url.replace('"', "%22")
                parts.append(f'@font-face {{ font-family: "{family}"; src: url("{address}") format("woff2"); font-weight: 100 900; '
                             f'font-style: normal; font-display: swap; }}\n:root {{ {variable}: "{family}", {fallback}; }}')
        return "\n".join(part for part in parts if part)

    @property
    def has_custom_heading_font(self):
        return bool(self.row.heading_font)

    @property
    def has_custom_body_font(self):
        return bool(self.row.body_font)

    # --- PDFs, email and sharing -----------------------------------------------------------------------------------

    def absolute(self, address):
        """A full web address for a path such as /media/x.png (SITE_URL is the public address of the site)."""
        return urljoin(settings.SITE_URL + "/", address)

    def letterhead_data_uri(self):
        """The letterhead logo as `data:image/png;base64,...` (a PDF may load `data:` addresses and nothing from the internet), or ""."""
        found = self._rendition(self.row.logo_letterhead, "max-600x200|format-png")
        if not found:
            return ""
        try:
            with found.file.open("rb") as handle:
                return "data:image/png;base64," + base64.b64encode(handle.read()).decode("ascii")
        except OSError:
            return ""

    def email_logo_absolute_url(self):
        """The email logo as a full web address, or ""."""
        found = self._rendition(self.row.logo_email, "max-480x160|format-png")
        return self.absolute(found.url) if found else ""


class Provider:
    """What `core.brand` asks for: the letterhead and email logos, read fresh each time (a PDF or an email is rare, a page is not)."""

    @staticmethod
    def letterhead_data_uri():
        return Brand().letterhead_data_uri()

    @staticmethod
    def email_logo_absolute_url():
        return Brand().email_logo_absolute_url()
