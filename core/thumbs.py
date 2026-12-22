"""Small copies of pictures for pages: WebP thumbnails, made once and kept in the media folder.

A page that shows a face 56 pixels wide must not send the 4 MB photo the person uploaded. This module makes square WebP copies of a public upload
(the faculty photo) at 96, 192 and 384 pixels, the first time a page asks for one, and gives the page their address.

    thumbnail(field_file, 96)     a `Thumb(url, resized)` for a public upload held in a file column. `url` is the address of the thumbnail,
                                  or of the original when no thumbnail could be made (a missing, damaged or enormous file). Never raises.
    render_webp(source, size)     the WebP bytes, width and height of a small copy of any picture file. Raises when the picture cannot be read.
    data_uri(source, size, ratio) the same as a `data:` address ("" when it cannot be made). For pictures that must never be copied into the
                                  public folder, such as a student's photo on the ID card preview: nothing is written to disk.
    thumbnail_paths(name, storage) the thumbnails on disk of one public upload, so that anonymising a person seals them with the original.

What a thumbnail is. A centred square crop (the pages show faces in a square with `object-fit: cover`, so the crop is the one the browser would make),
never larger than the original, rotated the way the camera meant it (the EXIF orientation is applied), in the sRGB colour space, with every piece of
metadata dropped (camera, date, GPS location, software). The original is only read. Nothing is ever deleted: a thumbnail of a photo that was
replaced stays where it is (it is small and has no page that links to it).

Where. `thumbs/<folder of the original>/<name>-<8 letters of a hash of the full path>-<size>-<modified time of the original>.webp` under the media
folder, so a changed original gets a new thumbnail and the old name never serves the wrong picture. The file is written under a temporary name and
renamed, so a visitor never gets a half-written file.

On ANY failure the page gets the original's address and the failure is logged (without the file name, which can be a person's name).
"""
import base64
import hashlib
import io
import logging
import os
import re
import uuid
from collections import namedtuple
from pathlib import Path, PurePosixPath

from django.conf import settings

logger = logging.getLogger("fcb.thumbs")

SIZES = (96, 192, 384)   # the widths a thumbnail may have, in pixels (the side of the square)
THUMBS_FOLDER = "thumbs"
QUALITY = 80             # WebP quality: faces stay clean and a 192 pixel square is about 8 KB
Thumb = namedtuple("Thumb", "url resized")
_FAILED = {}             # (original name, size, modified time) of pictures that could not be made small: not tried again in this process
_FAILED_LIMIT = 500


def bucket(pixels):
    """The smallest thumbnail size (96, 192 or 384) that is at least `pixels` wide, or 384 when the picture is shown larger than that."""
    for size in SIZES:
        if pixels <= size:
            return size
    return SIZES[-1]


# --- making a small copy -------------------------------------------------------------------------------------------------------

def _crop_box(width, height, ratio_w, ratio_h):
    """The centred box of a `width` by `height` picture that has the shape ratio_w : ratio_h."""
    if width * ratio_h > height * ratio_w:  # too wide: cut the sides
        new = max(1, round(height * ratio_w / ratio_h))
        left = (width - new) // 2
        return (left, 0, left + new, height)
    new = max(1, round(width * ratio_h / ratio_w))
    top = (height - new) // 2
    return (0, top, width, top + new)


def _to_srgb(image, icc):
    """The picture in the sRGB colour space, when it came with another colour profile (a phone's wide-gamut photo). Anything odd: unchanged."""
    if not icc or image.mode != "RGB":
        return image
    try:
        from PIL import ImageCms

        return ImageCms.profileToProfile(image, ImageCms.ImageCmsProfile(io.BytesIO(icc)), ImageCms.createProfile("sRGB"), outputMode="RGB")
    except Exception:  # noqa: BLE001 - a profile Pillow cannot use must not stop the thumbnail; the colours are then as stored
        return image


def render_webp(source, size, ratio=(1, 1), quality=QUALITY):
    """A small WebP copy of the picture in `source` (a path or an open binary file): returns (bytes, width, height).

    `ratio` is the shape to crop to, (1, 1) for a square, (5, 6) for an ID card photo, or None to keep the shape. The longest side becomes
    `size` pixels, and a picture smaller than that is not enlarged. The camera's rotation is applied, the colours are converted to sRGB and no
    metadata is written. Raises ValueError for a picture over `settings.IMAGE_MAX_PIXELS`, and whatever Pillow raises for a file it cannot read."""
    from PIL import Image, ImageOps

    from .files import max_image_pixels, strict_decoding

    with strict_decoding(), Image.open(source) as opened:
        if opened.width * opened.height > max_image_pixels():
            raise ValueError("The picture has too many pixels.")
        icc = opened.info.get("icc_profile")
        if opened.format == "JPEG":
            opened.draft("RGB", (size * 2, size * 2))  # a JPEG can be decoded at a half, quarter or eighth of its size: much faster
        opened.load()
        image = ImageOps.exif_transpose(opened)
    has_alpha = image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info)
    image = image.convert("RGBA" if has_alpha else "RGB")
    if ratio:
        image = image.crop(_crop_box(image.width, image.height, *ratio))
    scale = min(1.0, size / max(image.size))
    if scale < 1.0:
        image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.Resampling.LANCZOS, reducing_gap=3.0)
    image = _to_srgb(image, icc)
    image.info = {}  # nothing from the original travels on: no EXIF, no GPS, no profile, no comment
    out = io.BytesIO()
    image.save(out, "WEBP", quality=quality, method=4)
    return out.getvalue(), image.width, image.height


def data_uri(source, size, ratio=(1, 1)):
    """`data:image/webp;base64,...` for a small copy of the picture, or "" when it cannot be made. Nothing is written to disk."""
    try:
        data, _, _ = render_webp(source, size, ratio)
    except Exception:  # noqa: BLE001 - the caller falls back to the original picture
        logger.warning("A picture could not be made small for a data address")
        return ""
    return "data:image/webp;base64," + base64.b64encode(data).decode("ascii")


# --- the cache on disk ---------------------------------------------------------------------------------------------------------

def _safe(text):
    """Letters, digits, dot, dash and underscore only, so that the storage never renames a thumbnail."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", text).strip(".") or "picture"


def _name_parts(original):
    """(folder, prefix) of the thumbnails of the upload `original`: the folder under `thumbs/` and the start of every file name in it."""
    path = PurePosixPath(str(original).replace("\\", "/"))
    folder = "/".join(_safe(part) for part in path.parent.parts if part not in ("", ".", ".."))
    digest = hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:8]
    return folder, f"{_safe(path.stem)[:60]}-{digest}-"


def thumb_name(original, size, modified):
    """The name, relative to the media folder, of the thumbnail of `original` at `size` pixels, made when the original was last changed at `modified`."""
    folder, prefix = _name_parts(original)
    return "/".join(part for part in (THUMBS_FOLDER, folder, f"{prefix}{size}-{int(modified)}.webp") if part)


def thumbnail_paths(original, storage):
    """The thumbnails on disk (paths) of the public upload `original`, any size and any time. [] when there are none or the storage is not a folder."""
    try:
        folder, prefix = _name_parts(original)
        found = Path(storage.path(THUMBS_FOLDER + ("/" + folder if folder else "")))
        return sorted(item for item in found.iterdir() if item.name.startswith(prefix) and item.suffix == ".webp" and item.is_file())
    except (OSError, NotImplementedError, ValueError):
        return []


def _write(path, data):
    """Write `data` to `path` so that nobody can read half a file: to a temporary name in the same folder, then a rename."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=getattr(settings, "FILE_UPLOAD_DIRECTORY_PERMISSIONS", None) or 0o777)
    scratch = path.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        scratch.write_bytes(data)
        if getattr(settings, "FILE_UPLOAD_PERMISSIONS", None) is not None:
            os.chmod(scratch, settings.FILE_UPLOAD_PERMISSIONS)
        os.replace(scratch, path)
    finally:
        if scratch.exists():  # only when the rename did not happen: our own scratch file
            scratch.unlink()


def _original_url(field_file):
    try:
        return field_file.url
    except Exception:  # noqa: BLE001
        return ""


def thumbnail(field_file, size=SIZES[0]):
    """The thumbnail of a public upload (a `FieldFile`, such as `faculty.photo`) at the nearest size of 96, 192 or 384 pixels, made now if it is not
    there yet. Returns `Thumb(url, resized)`; `resized` is False when `url` is the original's address because no thumbnail could be made, and
    "" when there is no file. Never raises, never changes or deletes the original."""
    if not field_file or not getattr(field_file, "name", ""):
        return Thumb("", False)
    original = _original_url(field_file)
    wanted = bucket(size)
    try:
        storage = field_file.storage
        modified = int(Path(storage.path(field_file.name)).stat().st_mtime)
        key = (field_file.name, wanted, modified)
        if key in _FAILED:
            return Thumb(original, False)
        name = thumb_name(field_file.name, wanted, modified)
        target = Path(storage.path(name))
        if not (target.is_file() and target.stat().st_size):
            try:
                with storage.open(field_file.name, "rb") as handle:
                    data, _, _ = render_webp(handle, wanted)
                _write(target, data)
            except Exception:
                if len(_FAILED) >= _FAILED_LIMIT:
                    _FAILED.clear()
                _FAILED[key] = True
                raise
        return Thumb(storage.url(name), True)
    except Exception:  # noqa: BLE001 - any failure at all: the page shows the original, as it did before thumbnails existed
        logger.warning("A thumbnail could not be made, the original is shown (a %s file)", Path(str(field_file.name)).suffix.lower() or "no-extension")
        return Thumb(original, False)
