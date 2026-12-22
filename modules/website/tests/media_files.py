"""Small valid files for the media tests, and a way to fill every video, gallery and banner slot.

The checks in `media_checks.py` read only the first bytes of a file, so a few real header bytes followed by zeros is a file they accept.
"""
import json
import uuid

from django.core.files.uploadedfile import SimpleUploadedFile

from modules.website.banners import SECTIONS
from modules.website.media_models import GalleryItem, VideoClip
from modules.website.models import StandardPage

MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41" + b"\x00" * 200
WEBM = (b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\xf7\x81\x01\x42\xf2\x81\x04\x42\xf3\x81\x08\x42\x82\x84webm\x42\x87\x81\x04\x42\x85\x81\x02"
        + b"\x00" * 200)
VTT = b"WEBVTT\n\n00:00.000 --> 00:02.000\nWelcome to the department.\n"


def upload(name, data, content_type="application/octet-stream"):
    return SimpleUploadedFile(name, data, content_type=content_type)


def make_clip(picture, title="Welcome to the department", *, link="", file=True, captions=True, poster=True, name="welcome.mp4", data=MP4):
    """A saved `VideoClip`: an uploaded MP4 (with captions and a poster unless told otherwise), or, with `link`, an embedded video."""
    clip = VideoClip(title=title, link=link)
    if link:
        file = captions = False
    if file:
        clip.file = upload(name, data, "video/mp4")
    if captions:
        clip.captions = upload("welcome.vtt", VTT, "text/vtt")
    if poster:
        clip.poster = picture("poster", 1400, 800)
    clip.full_clean()
    clip.save()
    return clip


def fill_media(row, picture, photos=3):
    """Fill the home page video, the home page gallery (`photos` photos) and every section banner of a saved brand row."""
    row.home_video = make_clip(picture)
    row.home_video_heading, row.home_gallery_heading = "Watch the film", "Life in the department"
    for section in SECTIONS:
        setattr(row, f"banner_{section.key}", picture(f"banner_{section.key}", 1700, 500))
        setattr(row, f"banner_{section.key}_alt", f"Picture for {section.label}")
    row.save()
    for number in range(photos):
        GalleryItem.objects.create(brand=row, image=picture(f"photo{number}", 1800, 1200), alt=f"Photo {number + 1} alt", caption=f"Caption {number + 1}",
                                   sort_order=number)
    return row


def video_block(clip):
    """The raw data of a VideoBlock in a page body."""
    return {"type": "video", "id": str(uuid.uuid4()), "value": {"video": clip.pk if clip else None}}


def gallery_block(title, photos):
    """The raw data of a GalleryBlock: `photos` are (picture, alt text, caption) triples."""
    items = [{"type": "item", "id": str(uuid.uuid4()), "value": {"image": image.pk if image else None, "alt": alt, "caption": caption}}
             for image, alt, caption in photos]
    return {"type": "gallery", "id": str(uuid.uuid4()), "value": {"title": title, "photos": items}}


def image_block(image, alt, caption=""):
    """The raw data of an ImageBlock in a page body."""
    return {"type": "image", "id": str(uuid.uuid4()), "value": {"image": image.pk if image else None, "alt": alt, "caption": caption}}


def make_page(site, blocks, slug="info", title="Information"):
    """A published standard page under the home page, whose body is `blocks` (raw block data). Its address is /<home slug>/<slug>/ ... see `page.url`."""
    return site.root_page.add_child(instance=StandardPage(title=title, slug=slug, body=json.dumps(blocks)))
