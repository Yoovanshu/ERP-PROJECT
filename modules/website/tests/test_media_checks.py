"""The checks behind the video slots: an uploaded video is judged by its first bytes and its size, a captions file by its text, and a link by its host."""
import pytest
from django.core.exceptions import ValidationError

from modules.website import media_checks as checks

from .media_files import MP4, VTT, WEBM, upload


def refused(check, name, data):
    with pytest.raises(ValidationError) as caught:
        check(upload(name, data))
    return " ".join(caught.value.messages)


# --- an uploaded video ---------------------------------------------------------------------------------------------

def test_a_real_mp4_and_a_real_webm_are_accepted():
    checks.video_file_problem(upload("film.mp4", MP4))
    checks.video_file_problem(upload("Film.WEBM", WEBM))  # the extension may be in capitals


def test_the_first_bytes_decide_not_the_name():
    assert checks.sniff_video(MP4) == "mp4" and checks.sniff_video(WEBM) == "webm"
    assert checks.sniff_video(b"%PDF-1.4 a document") == "" and checks.sniff_video(b"") == ""


def test_a_document_with_a_video_name_is_refused_with_a_plain_message():
    message = refused(checks.video_file_problem, "film.mp4", b"%PDF-1.4 this is a document that only has a video name" + b"0" * 500)
    assert "not a real MP4 video" in message and "whatever its name says" in message


def test_a_webm_called_mp4_and_an_mp4_called_webm_are_refused():
    assert "not a real MP4" in refused(checks.video_file_problem, "film.mp4", WEBM)
    assert "not a real WEBM" in refused(checks.video_file_problem, "film.webm", MP4)


@pytest.mark.parametrize("brand", [b"heic", b"avif", b"mif1", b"qt  "])
def test_a_picture_or_quicktime_file_that_uses_the_mp4_wrapper_is_refused(brand):
    data = b"\x00\x00\x00\x18ftyp" + brand + b"\x00" * 100
    assert "not a real MP4" in refused(checks.video_file_problem, "film.mp4", data)


@pytest.mark.parametrize("name", ["film.mov", "film.avi", "film.mkv", "film", "film.mp4.exe"])
def test_only_mp4_and_webm_names_are_accepted(name):
    assert "Only MP4 and WebM" in refused(checks.video_file_problem, name, MP4)


def test_an_empty_file_is_refused():
    assert "empty" in refused(checks.video_file_problem, "film.mp4", b"")


def test_an_oversized_video_is_refused_with_the_limit_in_the_message(settings):
    settings.VIDEO_MAX_MB = 1
    message = refused(checks.video_file_problem, "film.mp4", MP4 + b"\x00" * (2 * 1024 * 1024))
    assert "3 MB" in message and "The limit is 1 MB" in message and "YouTube or Vimeo" in message


def test_the_limit_is_a_setting_with_a_default_of_fifty_megabytes(settings):
    from django.conf import settings as real

    assert real.VIDEO_MAX_MB == 50
    settings.VIDEO_MAX_MB = 2
    checks.video_file_problem(upload("film.mp4", MP4 + b"\x00" * 1_000_000))  # 1 MB is under 2 MB
    settings.VIDEO_MAX_MB = 50
    checks.video_file_problem(upload("film.mp4", MP4 + b"\x00" * 3_000_000))  # and 3 MB is under 50 MB


def test_a_file_saved_earlier_is_not_read_again():
    class Saved:  # a FieldFile of a stored row has _committed True
        _committed = True

    checks.video_file_problem(Saved())
    checks.captions_problem(Saved())


# --- captions --------------------------------------------------------------------------------------------------------

def test_a_webvtt_file_is_accepted_with_or_without_a_byte_order_mark():
    checks.captions_problem(upload("c.vtt", VTT))
    checks.captions_problem(upload("c.vtt", b"\xef\xbb\xbf" + VTT))
    checks.captions_problem(upload("C.VTT", b"WEBVTT"))


def test_a_captions_file_must_start_with_webvtt():
    assert "WEBVTT" in refused(checks.captions_problem, "c.vtt", b"1\n00:00:01,000 --> 00:00:02,000\nA subrip file\n")
    assert "WEBVTT" in refused(checks.captions_problem, "c.vtt", b"WEBVTTX not the marker")


def test_a_captions_file_must_end_in_vtt_and_be_small_and_utf8():
    assert "ends in .vtt" in refused(checks.captions_problem, "c.srt", VTT)
    assert "512 KB" in refused(checks.captions_problem, "c.vtt", VTT + b"x" * (600 * 1024))
    assert "UTF-8" in refused(checks.captions_problem, "c.vtt", b"WEBVTT\n\n" + "caf\xe9".encode("latin-1"))


# --- a YouTube or Vimeo link -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("address", [
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "https://youtube.com/watch?v=dQw4w9WgXcQ&t=30s", "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://youtu.be/dQw4w9WgXcQ", "https://www.youtube.com/embed/dQw4w9WgXcQ", "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ",
    "https://www.youtube.com/shorts/dQw4w9WgXcQ", "  https://www.youtube.com/watch?v=dQw4w9WgXcQ  ", "http://www.youtube.com/watch?v=dQw4w9WgXcQ",
])
def test_every_usual_youtube_address_gives_the_same_video(address):
    found = checks.parse_embed(address)
    assert found == ("youtube", "dQw4w9WgXcQ", "", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")


@pytest.mark.parametrize("address, expected", [
    ("https://vimeo.com/76979871", ("vimeo", "76979871", "", "https://vimeo.com/76979871")),
    ("https://www.vimeo.com/76979871", ("vimeo", "76979871", "", "https://vimeo.com/76979871")),
    ("https://vimeo.com/76979871/abcdef1234", ("vimeo", "76979871", "abcdef1234", "https://vimeo.com/76979871/abcdef1234")),
    ("https://player.vimeo.com/video/76979871?h=abcdef1234", ("vimeo", "76979871", "abcdef1234", "https://vimeo.com/76979871/abcdef1234")),
])
def test_vimeo_addresses_keep_the_privacy_hash_of_an_unlisted_video(address, expected):
    assert checks.parse_embed(address) == expected


@pytest.mark.parametrize("address", [
    "https://example.com/watch?v=dQw4w9WgXcQ",  # another host
    "https://www.youtube.com.evil.example/watch?v=dQw4w9WgXcQ",  # a look-alike: the host only starts with youtube
    "https://evil.example/?u=https://www.youtube.com/watch?v=dQw4w9WgXcQ",  # youtube only in the query
    "https://evil.example/www.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://notyoutube.com/watch?v=dQw4w9WgXcQ", "https://youtube.com@evil.example/watch?v=dQw4w9WgXcQ", "https://user:pw@www.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://www.youtube.com:8443/watch?v=dQw4w9WgXcQ",
    "javascript:alert(1)", "ftp://www.youtube.com/watch?v=dQw4w9WgXcQ", "data:text/html,<iframe src=https://www.youtube.com>", "//www.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://www.youtube.com/watch?v=short", "https://www.youtube.com/watch?v=dQw4w9WgXcQ0", "https://www.youtube.com/watch", "https://www.youtube.com/",
    "https://www.youtube.com/channel/dQw4w9WgXcQ", "https://vimeo.com/channels/staffpicks/76979871", "https://vimeo.com/abc", "https://vimeo.com/76979871/zzzz",
    "https://player.vimeo.com/video/76979871/extra", "https://vimeo.com/", "", None, "not a link at all",
])
def test_anything_that_is_not_exactly_a_youtube_or_vimeo_video_is_refused(address):
    assert checks.parse_embed(address) is None


def test_the_message_for_a_bad_link_says_what_to_do():
    assert "YouTube or Vimeo" in checks.EMBED_PROBLEM and "address bar" in checks.EMBED_PROBLEM
