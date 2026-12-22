"""The .ics file of a public seminar or viva is escaped as RFC 5545 says.

The title, the venue and the scholar's name are typed by people. A line break in one of them used to start a new line in the calendar file, so a
title could add an alarm, an attachment or a link to the file a visitor opens in their calendar.
"""
import datetime

import pytest
from django.urls import reverse
from django.utils import timezone

from modules.phd import ics
from modules.phd.models import Milestone, PhDScholar, Supervision

INJECTION = "Saving among gig workers\r\nATTACH:https://attacker.example/x.exe\r\nBEGIN:VALARM\r\nACTION:DISPLAY"


@pytest.fixture
def scholar(student, faculty):
    item = PhDScholar.objects.create(student=student, stage="research", research_area="Finance", tentative_title="Saving among gig workers")
    Supervision.objects.create(scholar=item, faculty=faculty, role="supervisor")
    return item


@pytest.fixture
def viva(scholar):
    return Milestone.objects.create(scholar=scholar, kind="viva", status="scheduled", is_public=True, venue_name="Conference Room",
                                    scheduled_at=timezone.now() + datetime.timedelta(days=7))


def unfolded(text):
    """The content lines of an .ics text, folded lines joined back together (a continuation line starts with a space or a tab)."""
    assert text.endswith("\r\n") and "\n" not in text.replace("\r\n", "")
    lines = []
    for line in text[:-2].split("\r\n"):
        if line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)
    return lines


def names(text):
    return [line.split(":", 1)[0].split(";", 1)[0] for line in unfolded(text)]


# --- escaping ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw, escaped", [
    ("plain words", "plain words"),
    ("a, b; c", "a\\, b\\; c"),
    ("back\\slash", "back\\\\slash"),
    ("one\ntwo", "one\\ntwo"),
    ("one\r\ntwo", "one\\ntwo"),
    ("one\rtwo", "one\\ntwo"),
    ("bell\x07 and nul\x00", "bell and nul"),
    ("\\;", "\\\\\\;"),
    (None, ""),
    ("Dr. Meera's study of ₹ fees", "Dr. Meera's study of ₹ fees"),
])
def test_a_text_value_is_escaped_the_way_the_standard_says(raw, escaped):
    assert ics.escape_text(raw) == escaped


def test_a_long_line_is_folded_at_75_bytes_and_never_inside_a_letter():
    line = "DESCRIPTION:" + "विश्वविद्यालय " * 20  # 3 bytes a letter
    folded = ics.fold(line)
    for piece in folded.split("\r\n"):
        assert len(piece.encode("utf-8")) <= 75
    assert folded.replace("\r\n ", "") == line  # unfolding gives the line back
    assert ics.fold("short") == "short"


# --- the file ---------------------------------------------------------------------------------------------------------------

def test_a_title_with_line_breaks_cannot_add_a_property_to_the_file(viva, scholar, client):
    scholar.tentative_title = INJECTION
    scholar.save()
    text = client.get(reverse("phd:calendar", args=[viva.pk])).content.decode()
    assert names(text) == ["BEGIN", "VERSION", "PRODID", "BEGIN", "UID", "DTSTAMP", "DTSTART", "DTEND", "SUMMARY", "LOCATION", "DESCRIPTION", "END", "END"]
    description = [line for line in unfolded(text) if line.startswith("DESCRIPTION:")][0]
    assert "\\nATTACH:https://attacker.example/x.exe\\nBEGIN:VALARM" in description  # kept as words inside the one line, harmless


def test_a_venue_and_a_name_with_line_breaks_cannot_add_a_property_either(viva, student, client):
    viva.venue_name = "Room 1\r\nURL:https://attacker.example"
    viva.save()
    student.full_name = "Asha Rao\nX-INJECTED:yes"
    student.save()
    text = client.get(reverse("phd:calendar", args=[viva.pk])).content.decode()
    assert "URL" not in names(text) and "X-INJECTED" not in names(text) and len(names(text)) == 13


def test_commas_semicolons_and_backslashes_in_the_words_are_escaped_in_the_file(viva, scholar, client):
    scholar.tentative_title = r"Fees, loans; and C:\costs"
    scholar.save()
    viva.venue_name = "Hall 2, North Block; ground floor"
    viva.save()
    lines = unfolded(client.get(reverse("phd:calendar", args=[viva.pk])).content.decode())
    assert "DESCRIPTION:Fees\\, loans\\; and C:\\\\costs" in lines
    assert "LOCATION:Hall 2\\, North Block\\; ground floor" in lines


def test_a_normal_seminar_file_is_unchanged_in_content_and_every_line_is_short(viva, student, client):
    response = client.get(reverse("phd:calendar", args=[viva.pk]))
    assert response["Content-Type"].startswith("text/calendar") and ".ics" in response["Content-Disposition"]
    text = response.content.decode()
    lines = unfolded(text)
    assert f"UID:{viva.pk}@commerce.du.ac.in" in lines and "LOCATION:Conference Room" in lines and "DESCRIPTION:Saving among gig workers" in lines
    assert f"SUMMARY:Viva voce: {student.full_name}".replace("Viva voce", viva.get_kind_display()) in lines
    assert lines[0] == "BEGIN:VCALENDAR" and lines[-1] == "END:VCALENDAR"
    assert all(len(piece.encode("utf-8")) <= 75 for piece in text.split("\r\n"))


def test_a_private_meeting_has_no_calendar_file(scholar, client):
    private = Milestone.objects.create(scholar=scholar, kind="rac", status="scheduled", is_public=False, scheduled_at=timezone.now() + datetime.timedelta(days=3))
    assert client.get(reverse("phd:calendar", args=[private.pk])).status_code == 404
