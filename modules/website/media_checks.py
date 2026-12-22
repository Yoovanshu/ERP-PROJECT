"""Checks for the media slots: an uploaded video, its captions file, and a YouTube or Vimeo address.

Pure functions, no database. The tables that use them are in `media_models.py`; what each slot is for, its size and what an empty slot does:
`brand/README.md`. A file is judged by what is inside it (its first bytes), never by its name or the type the browser claims.

- `video_file_problem(upload)`: a real MP4 or WebM of at most `settings.VIDEO_MAX_MB` megabytes (default 50).
- `captions_problem(upload)`: a WebVTT file (text that starts with WEBVTT), UTF-8, at most 512 KB.
- `parse_embed(address)`: ("youtube" | "vimeo", id, hash, watch address) for a YouTube or Vimeo link, or None for anything else (any other host,
  a look-alike host, a link with a user name or an odd port in it).
"""
import math
import re
from collections import namedtuple
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError

MB = 1024 * 1024
MAX_CAPTIONS_BYTES = 512 * 1024
VIDEO_EXTENSIONS = (".mp4", ".webm")
NOT_A_VIDEO_BRANDS = (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1", b"avif", b"avis", b"crx ", b"qt  ")  # pictures and QuickTime
EBML = b"\x1a\x45\xdf\xa3"  # every Matroska and WebM file starts with this

Embed = namedtuple("Embed", "provider video_id extra watch_url")
PROVIDER_NAMES = {"youtube": "YouTube", "vimeo": "Vimeo"}
YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
VIMEO_ID = re.compile(r"^\d{6,12}$")
VIMEO_HASH = re.compile(r"^[A-Fa-f0-9]{6,24}$")
YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "www.youtube-nocookie.com", "youtube-nocookie.com", "youtu.be")
VIMEO_HOSTS = ("vimeo.com", "www.vimeo.com", "player.vimeo.com")
EMBED_PROBLEM = ("This is not a YouTube or Vimeo address. Only links from YouTube or Vimeo work here. Copy the address from the browser's address bar, "
                 "for example https://www.youtube.com/watch?v=... or https://vimeo.com/123456789.")


def _head(upload, size=64):
    upload.seek(0)
    data = upload.read(size)
    upload.seek(0)
    return data


def sniff_video(head):
    """What the first bytes say a video file is: "mp4", "webm", or "" for anything else (a picture, a MOV, a renamed document)."""
    if head[4:8] == b"ftyp" and head[8:12] not in NOT_A_VIDEO_BRANDS:
        return "mp4"
    if head[:4] == EBML and b"webm" in head[:64]:
        return "webm"
    return ""


def video_file_problem(upload):
    """Validator for an uploaded video: MP4 or WebM by its real content, not empty, at most `VIDEO_MAX_MB` megabytes. A file saved earlier (its `_committed` is True) is not read again; a bare upload is always checked.
    Raises ValidationError with a plain sentence for the editor."""
    if getattr(upload, "_committed", False):
        return
    limit = int(getattr(settings, "VIDEO_MAX_MB", 50))
    if upload.size > limit * MB:
        raise ValidationError(f"This video is {math.ceil(upload.size / MB)} MB. The limit is {limit} MB. Make the video smaller (the guide shows how), "
                              "or put it on YouTube or Vimeo and paste the link instead.")
    extension = Path(upload.name).suffix.lower()
    if extension not in VIDEO_EXTENSIONS:
        raise ValidationError("Only MP4 and WebM videos can be uploaded. Convert the video to MP4 first, or paste a YouTube or Vimeo link.")
    if not upload.size:
        raise ValidationError("This file is empty. Choose the video file again.")
    found = sniff_video(_head(upload))
    if found != extension[1:]:
        raise ValidationError(f"This is not a real {extension[1:].upper()} video, whatever its name says. Export it again as {extension[1:].upper()} "
                              "and upload that file.")


def captions_problem(upload):
    """Validator for a captions file: a `.vtt` file of at most 512 KB, saved as UTF-8, whose text starts with WEBVTT. A file saved earlier (its `_committed` is True) is not read again; a bare upload is always checked."""
    if getattr(upload, "_committed", False):
        return
    if Path(upload.name).suffix.lower() != ".vtt":
        raise ValidationError("Captions must be a WebVTT file that ends in .vtt.")
    if upload.size > MAX_CAPTIONS_BYTES:
        raise ValidationError("This captions file is larger than 512 KB. A caption file for a short video is far smaller; check that it is the right file.")
    upload.seek(0)
    raw = upload.read(MAX_CAPTIONS_BYTES + 1)
    upload.seek(0)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValidationError("This captions file is not saved as UTF-8 text. Save it again as UTF-8.") from None
    if not re.match(r"WEBVTT(?:[ \t\r\n]|$)", text):
        raise ValidationError("This is not a WebVTT captions file: the text must begin with the word WEBVTT.")


def _watch(provider, video_id, extra):
    if provider == "youtube":
        return f"https://www.youtube.com/watch?v={video_id}"
    return f"https://vimeo.com/{video_id}" + (f"/{extra}" if extra else "")


def _youtube_id(parts):
    host, segments = parts.hostname, [s for s in parts.path.split("/") if s]
    if host == "youtu.be":
        return segments[0] if len(segments) == 1 else ""
    if segments[:1] == ["watch"] and len(segments) == 1:
        return (parse_qs(parts.query).get("v") or [""])[0]
    if len(segments) == 2 and segments[0] in ("embed", "shorts", "live", "v"):
        return segments[1]
    return ""


def _vimeo_id(parts):
    segments = [s for s in parts.path.split("/") if s]
    if parts.hostname == "player.vimeo.com":
        if len(segments) != 2 or segments[0] != "video":
            return "", ""
        return segments[1], (parse_qs(parts.query).get("h") or [""])[0]
    if len(segments) in (1, 2):
        return segments[0], segments[1] if len(segments) == 2 else (parse_qs(parts.query).get("h") or [""])[0]
    return "", ""


def parse_embed(address):
    """The provider, video id and (for Vimeo) privacy hash of a YouTube or Vimeo link, as an `Embed` whose `watch_url` is the plain public address.
    Returns None when the address is not exactly such a link: a different host, a scheme other than http or https, a user name or port in it, an odd
    id. An `http:` address is accepted and the result is always the plain `https:` form. Only the host name is trusted after parsing; the id must match the provider's own pattern."""
    try:
        parts = urlsplit((address or "").strip())
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or port not in (None, 80, 443) or parts.username or parts.password:
        return None
    if host in YOUTUBE_HOSTS:
        video_id = _youtube_id(parts)
        return Embed("youtube", video_id, "", _watch("youtube", video_id, "")) if YOUTUBE_ID.match(video_id) else None
    if host in VIMEO_HOSTS:
        video_id, extra = _vimeo_id(parts)
        if not VIMEO_ID.match(video_id) or (extra and not VIMEO_HASH.match(extra)):
            return None
        return Embed("vimeo", video_id, extra, _watch("vimeo", video_id, extra))
    return None
