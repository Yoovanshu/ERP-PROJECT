"""Making PDFs safely. Every PDF in the system (letters, ID cards) goes through `render_pdf`.

WeasyPrint turns HTML into a PDF, and while it does it will load anything the HTML points at: an image from the web, a file
from the server's disk (`<img src="file:///etc/passwd">`), even a whole file attached to the PDF
(`<a rel="attachment" href="db.sqlite3">`), or a web address inside the server's own network. Letter wording is typed by
office staff, so the loader is locked down. `safe_url_fetcher` allows only:

- `data:` addresses (a photo or QR code written into the page itself), and
- files that really live (after following any symbolic link) inside a folder listed in the setting `PDF_ALLOWED_DIRS`
  (default: the fonts and images folders under `ui/static/ui`).

Everything else is refused and logged on the `fcb.security` logger; WeasyPrint then skips that one picture or file and
carries on. Relative addresses are read against the fonts folder (`render_pdf` sets it as the base address).
"""
import logging
import re
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from django.conf import settings

security_log = logging.getLogger("fcb.security")
SCHEME = re.compile(r"^([a-zA-Z][a-zA-Z0-9.+-]*):")


class PdfEngineMissing(RuntimeError):
    """The PDF library could not start (on Windows this means its GTK runtime is not installed). Letters wait until it can."""


class RefusedUrl(PermissionError):
    """The PDF engine asked for an address that letters are not allowed to load."""


def fonts_dir():
    """The folder holding the letterhead fonts: the base for relative links in a PDF."""
    return (Path(settings.BASE_DIR) / "ui" / "static" / "ui" / "fonts").resolve()


def allowed_dirs():
    """The folders a PDF may read files from (setting PDF_ALLOWED_DIRS), as resolved real paths."""
    chosen = getattr(settings, "PDF_ALLOWED_DIRS", None) or [fonts_dir(), Path(settings.BASE_DIR) / "ui" / "static" / "ui" / "img"]
    return [Path(folder).resolve() for folder in chosen]


def default_base_url():
    """The address relative links in a PDF are read against: the fonts folder, with a closing slash."""
    return fonts_dir().as_uri() + "/"


def _describe(url):
    """A short, secret-free description of a refused address for the log: scheme, host and path only (no login, no query)."""
    parts = urlsplit(str(url))
    return f"{parts.scheme or 'relative'}://{parts.hostname or ''}{parts.path}"[:200]


def check_url(url):
    """The address to load, or RefusedUrl. A `data:` address passes as it is; a file address (or a relative path, read against
    the fonts folder) passes only as the resolved real path inside an allowed folder, so `..` and symbolic links cannot leave it."""
    text = str(url).strip()
    if not text or "\x00" in text:
        raise RefusedUrl("not a valid address")
    found = SCHEME.match(text)
    scheme = found.group(1).lower() if found else ""
    if scheme == "data":
        return text
    if scheme not in ("", "file"):
        raise RefusedUrl(f"{scheme} addresses are not allowed in letters")
    parts = urlsplit(text)
    if scheme == "file" and parts.netloc not in ("", "localhost"):
        raise RefusedUrl("file addresses on other computers are not allowed")
    path = Path(url2pathname(parts.path))
    if scheme == "" and not path.is_absolute():
        path = fonts_dir() / path
    try:
        real = path.resolve()
    except (OSError, RuntimeError, ValueError) as error:
        raise RefusedUrl("not a valid file address") from error
    if not any(real.is_relative_to(folder) for folder in allowed_dirs()):
        raise RefusedUrl("that file is outside the folders letters may use")
    if real.is_dir():
        raise RefusedUrl("a folder is not a file")
    return real.as_uri()


def _fetch(url):
    """Hand an allowed address to WeasyPrint's own loader (its class in version 68 and later, a function before)."""
    try:
        from weasyprint.urls import URLFetcher
    except ImportError:
        from weasyprint import default_url_fetcher

        return default_url_fetcher(url)
    return URLFetcher(allowed_protocols={"data", "file"}).fetch(url)


def safe_url_fetcher(url, *args, **kwargs):
    """WeasyPrint's `url_fetcher` for every PDF: loads `data:` addresses and files inside PDF_ALLOWED_DIRS, refuses the rest
    by raising RefusedUrl (WeasyPrint logs it and skips that resource). Refusals go to the `fcb.security` log."""
    try:
        allowed = check_url(url)
    except RefusedUrl as reason:
        security_log.warning("PDF engine refused to load %s (%s)", _describe(url), reason)
        raise
    return _fetch(allowed)


safe_url_fetcher._fail_on_errors = False  # WeasyPrint 68 and later reads this on every fetcher it is given


def render_pdf(html, base_url=None):
    """The PDF (bytes) for a finished HTML page, loading nothing except what `safe_url_fetcher` allows.
    Raises PdfEngineMissing if the PDF library cannot start (no Pango or GTK on this computer)."""
    try:
        from weasyprint import HTML
    except (ImportError, OSError) as error:
        raise PdfEngineMissing(
            "This computer cannot make PDFs yet: the PDF engine (WeasyPrint and its Pango or GTK files) did not start. "
            "The request stays approved. Install Pango (see README.md), then press Issue again."
        ) from error
    return HTML(string=html, base_url=base_url or default_base_url(), url_fetcher=safe_url_fetcher).write_pdf()
