"""Rules for uploads, and for who may open a private file.

Uploads are judged by what is inside the file, never by the name or the type the browser claims:

    problem = files.upload_problem(self.cleaned_data.get("receipt"))
    if problem: raise forms.ValidationError(problem)

`sniff` reads the first bytes and says what the file really is. `upload_problem` refuses the wrong kind, an empty or
oversize file, a name that lies about the kind, and a broken or enormous photo. `clean_image` rewrites a photo without its
hidden metadata (GPS location, camera details). `clean_name` makes a file name safe to keep and to show.

Who may open a private file, and the audit row for each open, are in core/file_access.py (re-exported here: `files.access_rule`).
Only the owner can open a file unless a module registers a rule; there is no blanket rule for the office, the Dean or the platform admin.
"""
import codecs
import contextlib
import io
import re
import threading
import unicodedata
import uuid
import warnings
import zipfile
from collections import namedtuple

from django.core.files.uploadedfile import SimpleUploadedFile

from .file_access import OWNER, Grant, access_rule, allowed_by_rules, grant, record_open  # noqa: F401

# --- what a file really is -----------------------------------------------------------------------------------------

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# real kind -> (group, MIME type, extension a stored copy gets, extensions the uploaded name may end in, plain description)
FORMATS = {
    "pdf": ("pdf", "application/pdf", "pdf", ("pdf",), "a PDF"),
    "jpeg": ("image", "image/jpeg", "jpg", ("jpg", "jpeg", "jpe", "jfif"), "a JPEG photo"),
    "png": ("image", "image/png", "png", ("png",), "a PNG image"),
    "webp": ("image", "image/webp", "webp", ("webp",), "a WEBP image"),
    "heic": ("image", "image/heic", "heic", ("heic", "heif"), "a HEIC photo"),
    "xlsx": ("sheet", XLSX_MIME, "xlsx", ("xlsx", "xlsm"), "an Excel workbook"),
    "csv": ("sheet", "text/csv", "csv", ("csv", "txt"), "a CSV file"),
}
KINDS = {  # what callers ask for -> the real kinds that count. "photo" leaves out HEIC, for places that must show or print the picture.
    "pdf": ("pdf",), "image": ("jpeg", "png", "webp", "heic"), "photo": ("jpeg", "png", "webp"), "sheet": ("xlsx", "csv")}
GROUP_NAMES = {"pdf": "PDF", "image": "photo (JPG or PNG)", "photo": "photo (JPG or PNG)", "sheet": "spreadsheet (Excel or CSV)"}
STORED_EXTENSIONS = {spec[2] for spec in FORMATS.values()}
INLINE_MIMES = frozenset(spec[1] for spec in FORMATS.values() if spec[0] in ("pdf", "image"))  # shown in the browser; the rest download
HEIC_BRANDS = (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1")
MAX_IMAGE_PIXELS = 40_000_000   # the default of settings.IMAGE_MAX_PIXELS: bigger photos are refused (a decompression bomb is a tiny file that unpacks huge)
MAX_PHOTO_MB = 5                # the default of settings.PHOTO_MAX_MB: the largest photo of a person
MAX_ZIP_BYTES = 50 * 1024 * 1024  # an .xlsx is a zip: refuse one that unpacks to more than this, or holds too many parts
MAX_ZIP_ENTRIES = 5000
HEAD_BYTES = 64 * 1024

Sniffed = namedtuple("Sniffed", "kind mime note", defaults=("",))
UNKNOWN = Sniffed("", "")


def max_image_pixels():
    """The most pixels (width times height) an uploaded picture may have: `settings.IMAGE_MAX_PIXELS` (default 40 megapixels)."""
    from django.conf import settings

    return int(getattr(settings, "IMAGE_MAX_PIXELS", MAX_IMAGE_PIXELS) or MAX_IMAGE_PIXELS)


def photo_max_mb():
    """The largest photo of a person in megabytes: `settings.PHOTO_MAX_MB` (default 5). Pass it as `max_mb` to `upload_problem` for a photo."""
    from django.conf import settings

    return int(getattr(settings, "PHOTO_MAX_MB", MAX_PHOTO_MB) or MAX_PHOTO_MB)


def _read_head(upload, size):
    try:
        upload.seek(0)
        return upload.read(size)
    finally:
        upload.seek(0)


def _spreadsheet_problem(upload):
    """None for a real .xlsx (a zip with [Content_Types].xml and xl/ parts), else why it is not one. Declared sizes are
    trusted because Python's zipfile never reads past the size a part declares, so a lie cannot unpack more than this."""
    try:
        with zipfile.ZipFile(upload) as archive:
            parts = archive.infolist()
            if len(parts) > MAX_ZIP_ENTRIES or sum(part.file_size for part in parts) > MAX_ZIP_BYTES:
                return "That spreadsheet unpacks to far more data than a normal one. Save it again from Excel as .xlsx and try again."
            names = {part.filename for part in parts}
    except (zipfile.BadZipFile, OSError, ValueError, EOFError, NotImplementedError, RuntimeError):
        return "That file is not a readable Excel workbook."
    finally:
        upload.seek(0)
    if "[Content_Types].xml" in names and any(name.startswith("xl/") for name in names):
        return None
    return "That file is not a readable Excel workbook."


def _looks_like_csv(head, whole):
    """Text: no NUL bytes, no markup, and valid UTF-8 (with or without a byte order mark) or Windows cp1252."""
    if not head.strip() or b"\x00" in head:
        return False
    if head.lstrip(codecs.BOM_UTF8).lstrip()[:1] == b"<":
        return False  # HTML or XML renamed .csv
    try:
        codecs.getincrementaldecoder("utf-8-sig")().decode(head, final=whole)
        return True
    except UnicodeDecodeError:
        pass
    try:
        head.decode("cp1252")
        return True
    except UnicodeDecodeError:
        return False


def sniff(upload):
    """What an upload really is, from its first bytes (the name and the browser's claim are ignored).

    Returns Sniffed(kind, mime, note). kind is "pdf", "jpeg", "png", "webp", "heic", "xlsx" or "csv"; anything else gives
    an empty kind ("unknown"), with `note` saying why when the reason is worth telling the person (an oversize zip).
    The upload is rewound afterwards."""
    head = _read_head(upload, HEAD_BYTES)
    kind = ""
    if head.startswith(b"%PDF-"):
        kind = "pdf"
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "png"
    elif head.startswith(b"\xff\xd8\xff"):
        kind = "jpeg"
    elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        kind = "webp"
    elif head[4:8] == b"ftyp" and head[8:12] in HEIC_BRANDS:
        kind = "heic"  # Pillow often cannot open HEIC, so this one is accepted on the magic bytes alone
    elif head.startswith(b"PK\x03\x04"):
        why = _spreadsheet_problem(upload)
        return Sniffed("xlsx", XLSX_MIME) if why is None else Sniffed("", "", why)
    elif _looks_like_csv(head, whole=len(head) < HEAD_BYTES):
        kind = "csv"
    return Sniffed(kind, FORMATS[kind][1]) if kind else UNKNOWN


# --- names ----------------------------------------------------------------------------------------------------------

def extension_of(name):
    """The lower-case ending of a file name, without the dot ("" if there is none)."""
    base = re.split(r"[\\/]", name or "")[-1].strip()
    return base.rpartition(".")[2].strip().lower() if "." in base.strip(".") else ""


def clean_name(name, ext="", limit=150):
    """A file name that is safe to keep and to show: the last part of any path (`/` or `\\`), no control characters or
    quotes, whitespace collapsed, at most `limit` characters, never starting with a dot. If nothing is left it is
    "file.<ext>". If the name has no ending and `ext` is given, `.ext` is added."""
    base = re.split(r"[\\/]", str(name or ""))[-1]
    base = "".join(c for c in base if unicodedata.category(c) not in ("Cc", "Cf", "Cs") and c not in "\"'`")
    base = re.sub(r"\s+", " ", base).strip().lstrip(".").strip()
    if ext and base and "." not in base:
        base = f"{base}.{ext}"
    if len(base) > limit:
        stem, dot, ending = base.rpartition(".")
        base = (stem[: limit - len(ending) - 1] + dot + ending) if dot and len(ending) < 12 else base[:limit]
    return base or (f"file.{ext}" if ext else "file")


# --- the checks -------------------------------------------------------------------------------------------------------

_pillow_lock = threading.Lock()


@contextlib.contextmanager
def strict_decoding():
    """Pillow reads a cut-off image as far as it goes, if its setting LOAD_TRUNCATED_IMAGES is on, and WeasyPrint turns that on for the
    whole process the moment it is imported. An upload must not be let through half read, so the strict setting is put back while
    we read it (one reader at a time, and the old setting is restored afterwards)."""
    from PIL import ImageFile

    with _pillow_lock:
        previous = ImageFile.LOAD_TRUNCATED_IMAGES
        ImageFile.LOAD_TRUNCATED_IMAGES = False
        try:
            yield
        finally:
            ImageFile.LOAD_TRUNCATED_IMAGES = previous


def _image_problem(upload, kind):
    """None for a photo Pillow can read in full and that is not enormous, else a plain reason."""
    from PIL import Image

    unreadable = "That photo could not be read. Try another one, or take a new photo."
    limit = max_image_pixels()
    too_big = f"That photo is too large (over {limit / 1_000_000:g} megapixels). Use a smaller one."
    expected = {"jpeg": ("JPEG", "MPO"), "png": ("PNG",), "webp": ("WEBP",)}[kind]  # phones often write MPO, a JPEG variant
    try:
        with warnings.catch_warnings(), strict_decoding():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            upload.seek(0)
            with Image.open(upload) as image:
                if image.format not in expected:
                    return unreadable
                if image.width * image.height > limit:
                    return too_big
                image.verify()
            upload.seek(0)
            with Image.open(upload) as image:
                image.load()  # verify() skips most of a JPEG; a full decode catches a cut-off file
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        return too_big
    except Exception:  # noqa: BLE001 - Pillow raises many kinds of error for a broken file; all mean "unreadable"
        return unreadable
    finally:
        upload.seek(0)
    return None


def upload_problem(upload, kinds=("pdf", "image"), max_mb=5):
    """A readable reason an upload is refused, or None. Use in form clean methods:

        problem = files.upload_problem(self.cleaned_data.get("receipt"))
        if problem: raise forms.ValidationError(problem)

    `kinds` are "pdf", "image" (JPEG, PNG, WEBP, HEIC), "photo" (the same without HEIC) and "sheet" (Excel .xlsx, CSV).
    The kind is read from the file's own bytes (`sniff`); the name must end the way that kind does; photos must open in
    Pillow, in full, and stay under 40 megapixels."""
    if not upload:
        return None
    if not getattr(upload, "size", 0):
        return "The file is empty. Choose the file again."
    if upload.size > max_mb * 1024 * 1024:
        return f"The file is larger than {max_mb} MB. Take a smaller photo or save the PDF again."
    found = sniff(upload)
    allowed = {kind for group in kinds for kind in KINDS.get(group, ())}
    if found.kind not in allowed:
        if found.note and "xlsx" in allowed:
            return found.note  # a zip that is not a usable workbook: say why, but only where a workbook is wanted
        return "Upload a " + " or ".join(GROUP_NAMES.get(k, k) for k in kinds) + "."
    ext = extension_of(getattr(upload, "name", ""))
    if ext and ext not in FORMATS[found.kind][3]:
        return f"The file name ends in .{ext} but the file is really {FORMATS[found.kind][4]}. Choose the original file again."
    if found.kind in ("jpeg", "png", "webp"):
        return _image_problem(upload, found.kind)
    return None


def clean_image(upload, kind):
    """The bytes of a JPEG, PNG or WEBP re-saved without hidden metadata (GPS, camera, software, comments).
    The picture looks the same: the camera's rotation is applied first, JPEG quality is 90, and a colour profile is kept.
    Raises ValueError for a file Pillow cannot read."""
    from PIL import Image, ImageOps

    try:
        upload.seek(0)
        with strict_decoding(), Image.open(upload) as image:
            if image.width * image.height > max_image_pixels():
                raise ValueError("That photo is too large.")
            image.load()
            icc = image.info.get("icc_profile")
            image = ImageOps.exif_transpose(image)
            out = io.BytesIO()
            if kind == "jpeg":
                if image.mode not in ("RGB", "L"):
                    image, icc = image.convert("RGB"), None
                image.save(out, "JPEG", quality=90, optimize=True, icc_profile=icc, comment=b"")
            elif kind == "png":
                image.save(out, "PNG", icc_profile=icc)
            else:
                image.save(out, "WEBP", quality=90, icc_profile=icc)
    except Exception as error:  # noqa: BLE001 - see _image_problem
        raise ValueError("That photo could not be read.") from error
    finally:
        upload.seek(0)
    return out.getvalue()


def sanitised(upload):
    """A safe copy of an accepted upload for a form that saves through a model's own file field (a public photo, say):
    a random name with the real extension, and a photo re-saved without hidden metadata. Check with `upload_problem` first."""
    found = sniff(upload)
    if not found.kind:
        raise ValueError(found.note or "This kind of file cannot be stored.")
    if found.kind in ("jpeg", "png", "webp"):
        data = clean_image(upload, found.kind)
    else:
        upload.seek(0)
        data = upload.read()
        upload.seek(0)
    return SimpleUploadedFile(f"{uuid.uuid4().hex}.{FORMATS[found.kind][2]}", data, content_type=found.mime)
