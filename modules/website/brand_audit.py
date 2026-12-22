"""The audit row for a save of Brand and media: what is compared, and what is written.

`BrandSettings.save` takes a `snapshot_saved` of the stored row before it saves and calls `record_change` afterwards (once the photo lists have been
saved too). The row is "create" the first time and "update" after, with the before and after values of only the slots that changed. Saving with no
change writes nothing. Everything compared is a number, a colour, a short text or a file name: no personal data, no file contents.

(`brand_services.py` re-exports these functions.)
"""
from core import audit

from .banner_models import banner_alt_field, banner_field
from .banners import SECTIONS

SNAPSHOT_FIELDS = ("logo_header_id", "logo_footer_id", "logo_signin_id", "favicon_id", "logo_letterhead_id", "logo_email_id", "social_preview_id",
                   "primary_light", "primary_dark", "accent_light", "accent_dark", "hero_image_id", "hero_alt", "strip_enabled",
                   "home_video_id", "home_video_heading", "home_gallery_heading",
                   *(banner_field(s.key) + "_id" for s in SECTIONS), *(banner_alt_field(s.key) for s in SECTIONS))


def _strip_of(row):
    return [[item.image_id, item.alt] for item in row.strip_items.all().order_by("sort_order")]


def _gallery_of(row):
    return [[item.image_id, item.alt, item.caption] for item in row.gallery_items.all().order_by("sort_order")]


def _font_names(row):
    return {"heading_font": row.heading_font.name if row.heading_font else "", "body_font": row.body_font.name if row.body_font else ""}


def snapshot(row):
    """What the audit log compares: ids, colours, texts, font file names, the strip as [picture id, alt text] pairs and the gallery as [picture id, alt text,
    caption] triples. No personal data."""
    values = {name: getattr(row, name) for name in SNAPSHOT_FIELDS}
    values.update(_font_names(row))
    values["strip"] = _strip_of(row)
    values["gallery"] = _gallery_of(row)
    return values


def snapshot_saved(pk):
    """`snapshot` of the row as it is stored now, or None when it is not stored yet (a first save)."""
    from .models import BrandSettings

    row = BrandSettings.objects.filter(pk=pk).first() if pk else None
    return snapshot(row) if row else None


def record_change(row, before):
    """Write the audit row for a save of the brand settings: "create" the first time, "update" after, with the before and after values of
    only the slots that changed. Called by `BrandSettings.save` once the photo lists have been saved too. Returns the audit event."""
    from .models import BrandSettings

    after = snapshot(row)
    created = before is None
    changes = audit.diff(snapshot(BrandSettings()) if created else before, after)  # a new row is compared with an empty one
    names = sorted(changes["after"] or changes["before"])
    if not created and not names:
        return None
    summary = "Brand and media settings " + ("created" if created else "changed") + (": " + ", ".join(names) if names else "")
    return audit.log("create" if created else "update", row, summary=summary, changes=changes)
