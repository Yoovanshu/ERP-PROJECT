"""Sample files for the upload tests."""
import io
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
HTML = b"<!doctype html><html><body><script>alert(1)</script></body></html>"
ELF = b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 64
HEIC = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 32


def upload(name, data, content_type="application/octet-stream"):
    return SimpleUploadedFile(name, data, content_type=content_type)


def picture(fmt="PNG", size=(40, 20), mode="RGB", **save):
    buffer = io.BytesIO()
    Image.new(mode, size, (200, 30, 30) if mode == "RGB" else 0).save(buffer, fmt, **save)
    return buffer.getvalue()


def jpeg_with_gps():
    """A 40 x 20 JPEG that claims to be rotated (orientation 6) and carries a camera name and a GPS position."""
    exif = Image.Exif()
    exif[0x010F] = "SnoopCam"
    exif[0x0110] = "Model Spy"
    exif[0x0112] = 6
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2], gps[3], gps[4] = "N", (28.0, 36.0, 40.0), "E", (77.0, 12.0, 30.0)
    return picture("JPEG", exif=exif)


def zipped(parts):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def small_xlsx():
    from openpyxl import Workbook

    book = Workbook()
    book.active.append(["name", "email"])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
