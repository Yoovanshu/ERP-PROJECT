"""The public check of an issued document: what a visitor may learn, and how they must ask.

A serial number is easy to guess (FCB/BON/2026-27/0142 is followed by 0143), so a serial alone never shows anything about a person.
A lookup needs the verification token, which is long and random: it is inside the QR code and the link printed on the document.
A visitor typing by hand gives both the serial number and the code (the end of the link), and both must belong to the same document.

What the public page shows:
- a genuine, valid or expired document: its title, the student's name, programme and batch, the serial number and the dates;
- a withdrawn document: only that it was withdrawn and the date. Never the reason, never the name (the reason stays with the office).
"""
import re

from .models import IssuedDocument

# A token as made by secrets.token_urlsafe: letters, digits, hyphen and underscore.
_TOKEN = re.compile(r"[A-Za-z0-9_-]{8,40}")


def clean_code(text):
    """The token from what a visitor typed or pasted: the bare code, or a whole link such as https://site/verify/<token>/.

    Returns "" when nothing in it looks like a token.
    """
    text = (text or "").strip()
    if "/" in text:
        parts = [part for part in text.split("?")[0].split("/") if part]
        text = parts[-1] if parts else ""
    return text if _TOKEN.fullmatch(text) else ""


def lookup(serial="", code=""):
    """The document for a serial number plus its verification code, or None.

    Both are needed. A serial alone, a code with a wrong serial, and a wrong code all give None, and the caller shows the same
    message for each, so a visitor cannot tell which part was right. A code alone (a scanned QR link) is enough: pass serial="".
    """
    token = clean_code(code)
    if not token:
        return None
    doc = IssuedDocument.objects.filter(verify_token=token).first()
    if doc is None:
        return None
    wanted = (serial or "").strip()
    if wanted and doc.serial_no.lower() != wanted.lower():
        return None
    return doc


def public_facts(doc):
    """The only things the public page may show about a document, as a plain dictionary (nothing else reaches the template).

    `state` is "withdrawn", "expired" or "valid". A withdrawn document carries its title, serial and withdrawal date only.
    """
    if doc.revoked_at:
        return {"state": "withdrawn", "title": doc.title, "serial_no": doc.serial_no, "withdrawn_on": doc.revoked_at}
    facts = {"state": "valid" if doc.is_valid else "expired", "title": doc.snapshot.get("title") or doc.title, "serial_no": doc.serial_no,
             "name": doc.snapshot.get("name", ""), "programme": doc.snapshot.get("programme", ""), "batch": doc.snapshot.get("batch", ""),
             "issued_at": doc.issued_at, "valid_until": doc.valid_until}
    return facts
