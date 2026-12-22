"""Serving `/media/` ourselves, with byte ranges.

The Docker stack lets Caddy serve `/media/` (Caddy answers byte-range requests by itself). The local apps do not have Caddy: the Mac and Windows apps
(`SERVE_MEDIA`) and the development server serve `/media/` through `config/urls.py`. Django's own `static.serve` ignores the `Range` header, and Safari will
not play an uploaded video from a server that does, so the video slots of the website would not work in Safari on a Mac. `serve` below is Django's view plus
one thing: it answers `Range: bytes=...` with HTTP 206 and the requested part of the file.

A request with no range, with several ranges, or with a range the server cannot read gets Django's own answer (a plain 200 is always allowed by the HTTP rules).
A range that starts after the end of the file gets 416. Paths are checked by Django's `safe_join`, so `..` cannot leave the media folder.

`documents/` is never served from here (a plain 404). Wagtail's website documents are stored in that folder, and Wagtail's own address
`/documents/<id>/<name>` is the only door to them, because only that one checks the privacy rules of the document's collection (a login or a password).
`docker/Caddyfile` refuses the same folder, so the local apps and the Docker stack behave alike.
"""
import mimetypes
import posixpath
import re
from pathlib import Path

from django.http import Http404, HttpResponse, StreamingHttpResponse
from django.utils._os import safe_join
from django.utils.http import http_date
from django.views.static import serve as django_serve

RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
CHUNK = 64 * 1024
NOT_SERVED_FROM_MEDIA = ("documents",)  # first folder names under media/ that only Django's own check may open


def byte_range(header, size):
    """The (first, last) byte positions, both included, that a `Range` header asks for in a file of `size` bytes.
    Returns None when the header is not one simple range (the caller then answers with the whole file), and raises ValueError when the range
    lies outside the file (the caller answers 416)."""
    found = RANGE.match((header or "").strip())
    if not found or found.group(1) == found.group(2) == "":
        return None
    first, last = found.groups()
    if first == "":  # "bytes=-500": the last 500 bytes
        length = int(last)
        if length == 0:
            raise ValueError("empty range")
        return max(size - length, 0), size - 1
    start = int(first)
    end = size - 1 if last == "" else min(int(last), size - 1)
    if start >= size or end < start:
        raise ValueError("range outside the file")
    return start, end


def _pieces(full, start, length):
    """The bytes from `start`, `length` of them, in chunks (a 50 MB video is never held in memory). The file closes when the last chunk has gone."""
    with full.open("rb") as handle:
        handle.seek(start)
        while length > 0:
            piece = handle.read(min(CHUNK, length))
            if not piece:
                break
            length -= len(piece)
            yield piece


def is_closed_folder(path):
    """True when `path` (as in `/media/<path>`) lies in a folder that must not be served from `/media/`: Wagtail's `documents/`.
    The path is cleaned the way the file system would read it (`a/../documents/x`, `./documents`, a backslash, capital letters on a case-insensitive disk)."""
    cleaned = posixpath.normpath(str(path).replace("\\", "/")).lstrip("/")
    return cleaned.split("/", 1)[0].casefold() in NOT_SERVED_FROM_MEDIA


def serve(request, path, document_root=None):
    """`django.views.static.serve` that also answers a single byte range. Used for `/media/` where Caddy is not in front.
    Every answer says `Accept-Ranges: bytes`; a missing file or a path outside the folder is refused by Django's own code (404 or 400).
    Errors: Http404 for anything under `documents/` (see the top of this file), whether the file exists or not."""
    if is_closed_folder(path):
        raise Http404("Not found")
    header = request.META.get("HTTP_RANGE")
    full = Path(safe_join(document_root, posixpath.normpath(path).lstrip("/")))
    if not header or not full.is_file():  # no range, or nothing Django would not handle itself (a missing file, a folder): its own answer
        response = django_serve(request, path, document_root=document_root)
        response["Accept-Ranges"] = "bytes"
        return response
    size = full.stat().st_size
    try:
        wanted = byte_range(header, size)
    except ValueError:
        refused = HttpResponse(status=416)
        refused["Content-Range"] = f"bytes */{size}"
        return refused
    if wanted is None:  # not one simple range: the whole file, as Django sends it
        response = django_serve(request, path, document_root=document_root)
        response["Accept-Ranges"] = "bytes"
        return response
    start, end = wanted
    content_type, encoding = mimetypes.guess_type(str(full))
    ranged = StreamingHttpResponse(_pieces(full, start, end - start + 1), status=206, content_type=content_type or "application/octet-stream")
    ranged["Content-Range"] = f"bytes {start}-{end}/{size}"
    ranged["Content-Length"] = str(end - start + 1)
    ranged["Accept-Ranges"] = "bytes"
    ranged["Last-Modified"] = http_date(full.stat().st_mtime)
    if encoding:
        ranged["Content-Encoding"] = encoding
    return ranged
