"""Plain public pages every official website is expected to have: the accessibility statement, the sitemap, the terms of use and the copyright and
linking policy (GIGW 3.0 asks for them). They are Django pages, not Wagtail pages, so they can never be deleted from the editor by mistake and
the words that depend on the settings (the contact, the sign-out times) never go stale.

The legal ones are DRAFTS for the legal office and say so on the page (`legal=True`): nobody should treat them as approved until the office does.
"""
import datetime

from django.conf import settings
from django.shortcuts import render

# The last time the accessibility checks were run. Change these when they are run again.
ACCESSIBILITY_CHECK = {
    "date": datetime.date(2026, 10, 29),
    "tool": "axe-core 4.14.0",
    "pages": 495,   # a page for each person counts once, from the crawl of that date (accessibility.md section 4.2)
    "runs": 1968,   # pages, themes and widths
    "keyboard_pages": 6,   # kinds of page of the keyboard check: sign-in, portal home, form, table, public home, a page with photos and videos
}


LEGAL_DRAFT_DATE = datetime.date(2026, 10, 23)  # when the text of the two legal drafts was last changed (shown on them)


def accessibility(request):
    """The accessibility statement for visitors. The contact is the website email of Site settings; the sign-out times are the real settings."""
    return render(request, "website/info/accessibility.html", {
        "check": ACCESSIBILITY_CHECK,
        "idle_staff": settings.SESSION_IDLE_MINUTES_STAFF,
        "idle_other": settings.SESSION_IDLE_MINUTES,
        "absolute_hours": settings.SESSION_ABSOLUTE_HOURS,
        "warn_minutes": max(1, settings.SESSION_WARNING_SECONDS // 60),
    })


def sitemap(request):
    """The sitemap: every main public page in groups (programmes come from the database through the page frame)."""
    return render(request, "website/info/sitemap.html")


def terms(request):
    """Terms of use. A draft for the legal office."""
    return render(request, "website/info/terms.html", {"legal": True, "updated": LEGAL_DRAFT_DATE})


def copyright_policy(request):
    """Copyright and linking policy. A draft for the legal office."""
    return render(request, "website/info/copyright.html", {"legal": True, "updated": LEGAL_DRAFT_DATE})
