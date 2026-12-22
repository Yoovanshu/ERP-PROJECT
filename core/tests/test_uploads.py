"""Uploads: the real type comes from the file's bytes, names are made safe and photos lose hidden metadata.
Nothing here writes outside the throwaway folders set in config/settings/test.py."""
import io
import re

import pytest
from PIL import Image

from core import files
from core.models import StoredFile

from .samples import ELF, HEIC, HTML, PDF, jpeg_with_gps, picture, small_xlsx, upload, zipped


# --- what a file really is -----------------------------------------------------------------------------------------

def test_the_kind_comes_from_the_bytes_not_from_the_name_or_the_browser():
    assert files.sniff(upload("a.txt", PDF, "text/plain")).kind == "pdf"
    assert files.sniff(upload("a.pdf", picture("PNG"), "application/pdf")) == ("png", "image/png", "")
    assert files.sniff(upload("a.png", picture("JPEG"))).kind == "jpeg"
    assert files.sniff(upload("a.jpg", picture("WEBP"))).kind == "webp"
    assert files.sniff(upload("a.bin", HEIC)).kind == "heic"
    assert files.sniff(upload("a.bin", small_xlsx())).mime == files.XLSX_MIME
    assert files.sniff(upload("a.bin", b"name,email\nAsha,asha@example.com\n")).kind == "csv"
    assert files.sniff(upload("a.csv", b"\xef\xbb\xbfname,city\nAsha,Delh\xc4\xab\n")).kind == "csv"  # UTF-8 with a byte order mark
    assert files.sniff(upload("a.csv", "name,city\nAsha,Caf\xe9\n".encode("cp1252"))).kind == "csv"  # saved by Excel on Windows


def test_a_big_upload_that_django_spooled_to_a_temporary_file_is_judged_the_same_way(db):
    from django.core.files.uploadedfile import TemporaryUploadedFile

    for name, data, kind in (("report.pdf", PDF + b"0" * (6 * 1024 * 1024), "pdf"), ("people.xlsx", small_xlsx(), "xlsx"), ("photo.jpg", picture("JPEG", size=(900, 700)), "jpeg")):
        spooled = TemporaryUploadedFile(name, "application/octet-stream", len(data), "utf-8")
        spooled.write(data)
        spooled.flush()
        assert files.sniff(spooled).kind == kind
        assert files.upload_problem(spooled, kinds=("pdf", "image", "sheet"), max_mb=15) is None
        stored = StoredFile.from_upload(spooled) if kind != "xlsx" else None
        assert stored is None or stored.mime == files.FORMATS[kind][1]
        spooled.close()


def test_sniffing_rewinds_the_upload():
    item = upload("a.pdf", PDF)
    files.sniff(item)
    assert item.read() == PDF


@pytest.mark.parametrize("data", [HTML, ELF, b"MZ\x90\x00\x03" + b"\x00" * 100, b"#!/bin/sh\nrm -rf /\n\x00", b"", b"<?xml version='1.0'?><svg/>",
                                  b"\xff\xfe\x00\x00", zipped({"a.txt": b"hello"})])
def test_anything_else_is_unknown(data):
    assert files.sniff(upload("x.pdf", data)).kind == ""


def test_html_or_a_program_renamed_pdf_is_refused():
    for data in (HTML, ELF, b"MZ\x90\x00\x03" + b"\x00" * 100):
        assert files.upload_problem(upload("receipt.pdf", data, "application/pdf")) == "Upload a PDF or photo (JPG or PNG)."
        assert files.upload_problem(upload("receipt.jpg", data, "image/jpeg")) == "Upload a PDF or photo (JPG or PNG)."
        assert files.upload_problem(upload("receipt.pdf", data), kinds=("pdf",)) == "Upload a PDF."


def test_a_real_small_pdf_is_accepted_whatever_the_browser_claims():
    assert files.upload_problem(upload("receipt.pdf", PDF, "application/pdf")) is None
    assert files.upload_problem(upload("receipt.pdf", PDF, "text/html"), kinds=("pdf",)) is None
    assert files.upload_problem(None) is None  # nothing uploaded: the form's own "required" check decides


def test_an_empty_file_and_an_oversize_file_are_refused():
    assert "empty" in files.upload_problem(upload("receipt.pdf", b""))
    big = PDF + b"0" * (2 * 1024 * 1024)
    assert files.upload_problem(upload("big.pdf", big), max_mb=1) == "The file is larger than 1 MB. Take a smaller photo or save the PDF again."
    assert files.upload_problem(upload("big.pdf", big), max_mb=3) is None


def test_a_name_that_lies_about_the_kind_is_refused():
    problem = files.upload_problem(upload("holiday.jpg", PDF))
    assert "ends in .jpg" in problem and "a PDF" in problem
    assert "a PNG image" in files.upload_problem(upload("holiday.jpg", picture("PNG")))
    assert files.upload_problem(upload("holiday.JPEG", picture("JPEG"))) is None
    assert files.upload_problem(upload("holiday", picture("JPEG"))) is None  # no ending at all: the stored copy gets the real one
    assert files.upload_problem(upload("receipt.pdf ", PDF)) is None  # a stray space after the ending does not matter


def test_sheets_csv_and_a_zip_bomb():
    assert files.upload_problem(upload("people.xlsx", small_xlsx()), kinds=("sheet",)) is None
    assert files.upload_problem(upload("people.csv", b"name,email\nA,a@example.com\n"), kinds=("sheet",)) is None
    assert files.upload_problem(upload("people.csv", b"name\x00email\n"), kinds=("sheet",)) == "Upload a spreadsheet (Excel or CSV)."
    assert files.upload_problem(upload("people.csv", b"<html><body>hi</body></html>"), kinds=("sheet",)) == "Upload a spreadsheet (Excel or CSV)."
    assert files.upload_problem(upload("people.xlsx", PDF), kinds=("sheet",)) == "Upload a spreadsheet (Excel or CSV)."
    parts = {"[Content_Types].xml": "<Types/>", "xl/workbook.xml": "<workbook/>"}
    bomb = zipped({**parts, "xl/worksheets/sheet1.xml": b"\x00" * (60 * 1024 * 1024)})
    assert len(bomb) < 1024 * 1024  # tiny on the wire, 60 MB once unpacked
    assert "unpacks to far more data" in files.upload_problem(upload("people.xlsx", bomb), kinds=("sheet",))
    many = zipped({**parts, **{f"xl/media/{n}.xml": "x" for n in range(files.MAX_ZIP_ENTRIES + 1)}})
    assert "unpacks to far more data" in files.upload_problem(upload("people.xlsx", many), kinds=("sheet",))
    not_a_workbook = zipped({"word/document.xml": "<doc/>", "[Content_Types].xml": "<Types/>"})
    assert files.upload_problem(upload("people.xlsx", not_a_workbook), kinds=("sheet",)) == "That file is not a readable Excel workbook."


def test_a_word_file_or_a_zip_sent_to_a_pdf_or_photo_form_gets_the_ordinary_message():
    docx = zipped({"[Content_Types].xml": "<Types/>", "word/document.xml": "<doc/>"})
    assert files.upload_problem(upload("letter.pdf", docx)) == "Upload a PDF or photo (JPG or PNG)."
    assert files.upload_problem(upload("archive.zip", zipped({"a.txt": "hello"}))) == "Upload a PDF or photo (JPG or PNG)."


def test_photos_must_open_and_stay_under_the_pixel_limit():
    assert files.upload_problem(upload("a.jpg", picture("JPEG"))) is None
    assert files.upload_problem(upload("a.webp", picture("WEBP"))) is None
    cut_off = picture("JPEG", size=(300, 300))[:-400]
    assert "could not be read" in files.upload_problem(upload("a.jpg", cut_off))
    assert "could not be read" in files.upload_problem(upload("a.png", b"\x89PNG\r\n\x1a\n" + b"junk" * 20))
    huge = picture("PNG", size=(7000, 6000), mode="L")  # 42 megapixels of nothing: a small file that unpacks huge
    assert len(huge) < 1024 * 1024
    assert "too large" in files.upload_problem(upload("huge.png", huge), max_mb=5)
    assert files.upload_problem(upload("phone.heic", HEIC)) is None  # HEIC is accepted on its first bytes alone (Pillow often cannot open it)
    assert files.upload_problem(upload("phone.heic", HEIC), kinds=("photo",)) == "Upload a photo (JPG or PNG)."


def test_a_cut_off_photo_is_refused_even_after_weasyprint_has_told_pillow_to_accept_them(monkeypatch):
    from PIL import ImageFile

    monkeypatch.setattr(ImageFile, "LOAD_TRUNCATED_IMAGES", True)  # WeasyPrint does this for the whole process when it is imported
    cut_off = picture("JPEG", size=(300, 300))[:-400]
    assert "could not be read" in files.upload_problem(upload("a.jpg", cut_off))
    with pytest.raises(ValueError):
        files.clean_image(upload("a.jpg", cut_off), "jpeg")
    assert ImageFile.LOAD_TRUNCATED_IMAGES is True  # and WeasyPrint's setting is back as it was


def test_a_phone_photo_in_the_multi_picture_jpeg_variant_is_accepted_and_cleaned():
    first, second = Image.new("RGB", (30, 20), (10, 200, 10)), Image.new("RGB", (30, 20), (200, 10, 10))
    buffer = io.BytesIO()
    first.save(buffer, "MPO", save_all=True, append_images=[second])
    assert files.sniff(upload("phone.jpg", buffer.getvalue())).kind == "jpeg"
    assert files.upload_problem(upload("phone.jpg", buffer.getvalue())) is None
    assert Image.open(io.BytesIO(files.clean_image(upload("phone.jpg", buffer.getvalue()), "jpeg"))).format == "JPEG"


# --- hidden photo metadata ---------------------------------------------------------------------------------------------

def test_a_jpeg_loses_its_gps_position_and_camera_details_but_keeps_how_it_looks():
    original = jpeg_with_gps()
    before = Image.open(io.BytesIO(original)).getexif()
    assert before.get_ifd(0x8825) and before[0x010F] == "SnoopCam"  # the test picture really carries them
    cleaned = files.clean_image(upload("holiday.jpg", original), "jpeg")
    image = Image.open(io.BytesIO(cleaned))
    after = image.getexif()
    assert not after.get_ifd(0x8825) and 0x010F not in after and 0x0110 not in after and "exif" not in image.info
    assert image.size == (20, 40)  # orientation 6 was applied: the picture looks the same, now stored upright
    assert 0x0112 not in after


def test_png_and_webp_are_re_saved_and_a_transparent_png_stays_transparent():
    buffer = io.BytesIO()
    Image.new("RGBA", (10, 10), (255, 0, 0, 0)).save(buffer, "PNG")
    png = Image.open(io.BytesIO(files.clean_image(upload("a.png", buffer.getvalue()), "png")))
    assert png.mode == "RGBA" and png.getpixel((1, 1))[3] == 0
    assert Image.open(io.BytesIO(files.clean_image(upload("a.webp", picture("WEBP")), "webp"))).format == "WEBP"


def test_text_notes_in_a_png_and_exif_in_a_webp_are_dropped_too():
    from PIL.PngImagePlugin import PngInfo

    notes = PngInfo()
    notes.add_text("Author", "Asha Rao")
    notes.add_text("Location", "28.6139 N, 77.2090 E")
    buffer = io.BytesIO()
    Image.new("RGB", (10, 10)).save(buffer, "PNG", pnginfo=notes)
    assert Image.open(io.BytesIO(buffer.getvalue())).text["Author"] == "Asha Rao"  # the test picture really carries it
    cleaned_png = Image.open(io.BytesIO(files.clean_image(upload("a.png", buffer.getvalue()), "png")))
    assert not getattr(cleaned_png, "text", {}) and "Author" not in cleaned_png.info
    exif = Image.Exif()
    exif[0x010F] = "SnoopCam"
    webp = io.BytesIO()
    Image.new("RGB", (10, 10)).save(webp, "WEBP", exif=exif)
    assert Image.open(io.BytesIO(webp.getvalue())).getexif()[0x010F] == "SnoopCam"
    assert 0x010F not in Image.open(io.BytesIO(files.clean_image(upload("a.webp", webp.getvalue()), "webp"))).getexif()


def test_stored_photo_has_no_gps_and_a_new_size(db):
    stored = StoredFile.from_upload(upload("holiday.jpg", jpeg_with_gps(), "image/jpeg"))
    with stored.file.open("rb") as handle:
        data = handle.read()
    assert not Image.open(io.BytesIO(data)).getexif().get_ifd(0x8825)
    assert stored.size == len(data) and stored.mime == "image/jpeg"


# --- names -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("given, ext, expected", [
    ("../../etc/passwd", "pdf", "passwd.pdf"),
    ("..\\..\\Windows\\system32\\evil.pdf", "pdf", "evil.pdf"),
    ("C:\\Users\\asha\\receipt.pdf", "pdf", "receipt.pdf"),
    ("re\x00ce\nipt\x1b.pdf", "pdf", "receipt.pdf"),
    ('my "final" receipt\'s copy.pdf', "pdf", "my final receipts copy.pdf"),
    ("  spaced   out \t name.pdf ", "pdf", "spaced out name.pdf"),
    ("invoice\u202egpj.exe", "pdf", "invoicegpj.exe"),  # a right-to-left override cannot disguise the ending
    (".htaccess", "pdf", "htaccess.pdf"),
    ("", "pdf", "file.pdf"),
    ("///", "jpg", "file.jpg"),
    ("\x00\x01\x02", "png", "file.png"),
    ("photo", "jpg", "photo.jpg"),
    ("मेरा रसीद.pdf", "pdf", "मेरा रसीद.pdf"),
])
def test_names_are_cleaned(given, ext, expected):
    assert files.clean_name(given, ext) == expected


def test_a_long_name_is_cut_to_150_characters_and_keeps_its_ending():
    name = files.clean_name("a" * 400 + ".pdf", "pdf")
    assert len(name) == 150 and name.endswith(".pdf")


def test_the_stored_path_holds_nothing_of_the_original_name(db):
    stored = StoredFile.from_upload(upload("../../Asha Rao passport scan.pdf", PDF, "text/html"))
    assert re.fullmatch(r"\d{4}/\d{2}/[0-9a-f]{32}\.pdf", stored.file.name)
    assert stored.original_name == "Asha Rao passport scan.pdf"
    assert stored.mime == "application/pdf"  # from the bytes; the browser said text/html
    again = StoredFile.from_upload(upload("Asha Rao passport scan.pdf", PDF))
    assert again.file.name != stored.file.name


def test_the_kind_sets_the_extension_of_the_stored_copy_even_for_a_lying_name(db):
    assert StoredFile.from_upload(upload("photo", picture("PNG"))).file.name.endswith(".png")
    assert StoredFile.from_upload(upload("photo", picture("PNG"))).original_name == "photo.png"


def test_a_kind_that_is_not_accepted_anywhere_cannot_be_stored(db):
    with pytest.raises(ValueError):
        StoredFile.from_upload(upload("evil.pdf", HTML, "application/pdf"))
    with pytest.raises(ValueError):
        StoredFile.from_upload(upload("evil.jpg", ELF, "image/jpeg"))
