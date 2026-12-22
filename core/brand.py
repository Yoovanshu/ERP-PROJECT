"""The seam between the platform and the brand settings (logo, colours, fonts) that the website module stores.

PDFs and emails live in `core` and in the Service Desk, which may not import the website module. The website module registers one
provider here when it starts (`register_provider`, in `modules/website/apps.py`), and code that needs a brand asset asks this file.
When nobody registered a provider, or the office has not uploaded the asset, every function answers with an empty string, so a PDF or an
email always works without a logo.

- `letterhead_logo()` the PDF letterhead logo as a `data:` address (the PDF engine may load those; see core/pdf.py), or "".
- `email_logo_url()` the email header logo as a full web address, or "".
- `email_html(html)` an HTML email body with the logo header put in front (plain emails and emails with no logo come back unchanged).
"""
from html import escape

_provider = None


def register_provider(provider):
    """Set the object that knows the brand assets. It needs two methods: `letterhead_data_uri()` and `email_logo_absolute_url()`,
    each returning text ("" when the slot is empty). Called once, when the website module starts. Returns the provider."""
    global _provider
    _provider = provider
    return provider


def _ask(method):
    """The text a provider method gives, or "" when there is no provider or it fails (a brand problem must never stop a PDF or an email)."""
    if _provider is None:
        return ""
    try:
        return getattr(_provider, method)() or ""
    except Exception:  # noqa: BLE001 - the brand is decoration; the letter or the email still goes out
        return ""


def letterhead_logo():
    """The letterhead logo as a `data:image/png;base64,...` address for the PDF engine, or "" when none is set."""
    return _ask("letterhead_data_uri")


def email_logo_url():
    """The email header logo as an absolute address (an email client cannot read a relative one), or "" when none is set."""
    return _ask("email_logo_absolute_url")


def email_html(html):
    """`html` with the logo header in front of it. Returns `html` unchanged when it is empty (a plain-text email stays plain) or when no
    email logo is set. The address is escaped, so it cannot add markup."""
    url = email_logo_url()
    if not html or not url:
        return html
    header = (f'<div style="padding:0 0 16px"><img src="{escape(url, quote=True)}" alt="Faculty of Commerce and Business" '
              'style="max-width:240px;height:auto;border:0"></div>')
    return header + html
