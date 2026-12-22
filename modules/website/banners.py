"""The sections of the public site and their banner slots.

One row per section. A banner slot is a named slot in Settings, Brand and media (tab "Section banners"): a picture and its alt text. A public page
shows the banner of the section it belongs to, above its heading. The section is found from the first part of the page address, so it works the
same for Wagtail pages and for pages that come from other modules.

A page that belongs to no listed section uses the slot "Default for any other page" (`OTHER`). A section with its own slot never falls back to that
default: an empty slot shows no banner to visitors and a note to editors. The home page, the error pages and the sign-in pages have no banner.

`SECTIONS` is the single list: the model fields (`banner_models.py`), the settings page, the placeholder text, the audit rows and the guide's table
are all made from it. To add a section, add a row here and make a migration; nothing else needs to change.
"""
from collections import namedtuple

Section = namedtuple("Section", "key label prefixes where")

OTHER = "other"
SECTIONS = (
    Section("programmes", "Programmes", ("/programmes/",), "The programmes list and every programme page"),
    Section("faculty", "Faculty and staff", ("/people/",), "The faculty and staff directory and each profile"),
    Section("admissions", "Admissions and results", ("/admissions/",), "Admissions, results and each admission round"),
    Section("research", "Research and journal", ("/research/",), "The research page, the journal and the PhD pages"),
    Section("events", "Events", ("/events/",), "The events list and each event"),
    Section("notices", "Notices", ("/notices/",), "The notice list and each notice"),
    Section("campus", "Campus now", ("/campus/",), "The live campus board and the halls page"),
    Section("placements", "Placements", ("/placements/",), "The placements page"),
    Section("timetable", "Timetables", ("/timetable/",), "The public timetables"),
    Section("student_life", "Student life", ("/student-life/",), "The student life page"),
    Section("grievance", "Raise a grievance", ("/grievance/",), "The grievance form, the receipt and the tracking page"),
    Section("verify", "Check a certificate", ("/verify/",), "Checking a certificate or letter"),
    Section("about", "About, Contact and curriculum", ("/about/", "/contact/", "/undergraduate-curriculum/"), "The About, Contact and curriculum pages"),
    Section(OTHER, "Default for any other page", (), "Any public page not in a section above: search, privacy notice, a new page"),
)
BY_KEY = {section.key: section for section in SECTIONS}
BANNER_SIZE = (1600, 400)  # pixels, 4 to 1; shown at that shape on a wide screen and at 5 to 2 on a phone
BANNER_HELP = "A wide picture, 1600 by 400 pixels (4 to 1), JPEG, PNG or WebP. Keep the important part in the middle: a phone shows it narrower."


def section_for_path(path):
    """The `Section` a public page address belongs to, for example "/events/12th-aicc/" gives Events. An address in no listed section, and an
    empty or odd one, gives the "Default for any other page" section. The home page ("/") has no banner; the caller decides that."""
    path = "/" + (path or "").lstrip("/")
    for section in SECTIONS:
        for prefix in section.prefixes:
            if path == prefix.rstrip("/") or path.startswith(prefix):
                return section
    return BY_KEY[OTHER]
