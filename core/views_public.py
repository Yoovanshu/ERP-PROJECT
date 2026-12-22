"""Public pages about security: `/.well-known/security.txt` (for scanners and researchers) and `/security/` (for people)."""
import datetime

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone


def security_contact():
    """Where to send a report: the setting SECURITY_CONTACT, or the website address of the department."""
    return settings.SECURITY_CONTACT or f"mailto:{settings.FCB['WEBSITE_EMAIL']}"


def security_txt(request):
    """The machine-readable file defined by RFC 9116. Plain text, UTF-8.

    `Expires` comes from SECURITY_TXT_EXPIRES (an ISO date and time); when it is empty the file says one year from the request, so it
    never goes out of date by itself. Nothing in it is secret.
    """
    expires = settings.SECURITY_TXT_EXPIRES
    if not expires:
        expires = (timezone.now() + datetime.timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        f"Contact: {security_contact()}",
        f"Expires: {expires}",
        "Preferred-Languages: en, hi",
        f"Canonical: {settings.SITE_URL}/.well-known/security.txt",
        f"Policy: {settings.SITE_URL}/security/",
    ]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; charset=utf-8")


def security_page(request):
    """"Reporting a security problem": how to report, what to include, what the department promises, what not to do."""
    contact = security_contact()
    return render(request, "core/security.html", {"contact": contact, "contact_label": contact.removeprefix("mailto:")})
