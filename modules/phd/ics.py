"""The calendar file (.ics, RFC 5545) for one public seminar or viva.

The words in it come from records people type (the scholar's tentative title, the venue, the scholar's name). A calendar file is a list of lines, so a title with a
line break in it could add a line of its own (an alarm, an attachment, a link) to the file a visitor opens in their calendar. Every text value is therefore
escaped the way section 3.3.11 of the standard says (backslash, semicolon, comma, line break), control characters are dropped, and long lines are folded at
75 bytes (section 3.1) so no reader cuts one in the middle of a letter.
"""
import datetime
import re

CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # everything but tab and the line breaks, which are handled on their own
STAMP = "%Y%m%dT%H%M%SZ"


def escape_text(value):
    """`value` as an iCalendar TEXT value: `\\` becomes `\\\\`, `;` `\\;`, `,` `\\,`, and any line break (CR, LF or both) the two characters `\\n`."""
    text = str(value if value is not None else "")
    text = text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    text = re.sub(r"\r\n|\r|\n", "\\\\n", text)
    return CONTROL.sub("", text)


def fold(line, limit=75):
    """`line` cut into pieces of at most `limit` bytes (UTF-8), the next pieces starting with one space, never inside a character. Pieces are joined with CRLF."""
    pieces, current, size = [], "", 0
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > limit:
            pieces.append(current)
            current, size = " " + char, 1 + width  # the folding space counts toward the limit of the next piece
            continue
        current += char
        size += width
    pieces.append(current)
    return "\r\n".join(pieces)


def calendar_text(milestone, now):
    """The whole .ics text for one milestone (a `Milestone` with a `scheduled_at`), written at `now`. Every value typed by a person is escaped."""
    start = milestone.scheduled_at.astimezone(datetime.timezone.utc)
    end = start + datetime.timedelta(hours=2)
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//FCB Digital Campus//PhD//EN", "BEGIN:VEVENT", f"UID:{milestone.pk}@commerce.du.ac.in",
        f"DTSTAMP:{now.astimezone(datetime.timezone.utc):{STAMP}}", f"DTSTART:{start:{STAMP}}", f"DTEND:{end:{STAMP}}",
        f"SUMMARY:{escape_text(milestone.get_kind_display())}: {escape_text(milestone.scholar.student.full_name)}",
        f"LOCATION:{escape_text(milestone.venue_name)}", f"DESCRIPTION:{escape_text(milestone.scholar.tentative_title)}", "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(fold(line) for line in lines) + "\r\n"
