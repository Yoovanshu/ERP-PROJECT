"""Who may see and change people records. The rule is docs/security/permission-matrix.md; this file is where the code keeps it.

| Person | Student records | Faculty and staff records | Sign-in accounts of faculty |
|---|---|---|---|
| Office staff | read, change, import, export | change | invite (link) |
| The Dean | read | read | invite (link) |
| Programme coordinator | read name, roll numbers, programme, batch, status of students of their programmes | no | no |
| Teacher | only the students of the groups they teach (class lists, registers, marks), never this page | no | no |
| Anyone else, the super admin included | no | no | no |

The student pages here are the office pages: they show contact details and the history of status changes. A coordinator sees a shorter
record without contact details, and only for students of their own programmes.
"""
import datetime
from urllib.parse import urlsplit

from django.utils import timezone

from core.permissions import is_office
from modules.academics import access

ADULT_AGE = 18  # section 2 of the DPDP Act: a child is a person under 18


def web_link(url):
    """`url` (trimmed) when it is a web address, http or https with a host, otherwise "". For a link a person typed onto a public page: a `javascript:`,
    `data:` or `file:` address must never become the target of a link."""
    text = str(url or "").strip()
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    return text if parts.scheme in ("http", "https") and parts.netloc else ""


def is_office_staff(user):
    return access.is_office_staff(user)


def coordinator_programmes(user):
    """The programmes this person coordinates now, as a set of text ids."""
    return access.coordinator_programmes(user)


def can_change_records(user):
    """Office staff change student, faculty and staff records and import students. The Dean reads."""
    return is_office_staff(user)


def can_see_student(user, student):
    """Office staff and the Dean see every student; a coordinator sees the students of their own programmes."""
    return is_office(user) or str(student.programme_id) in coordinator_programmes(user)


def sees_contact_details(user):
    """Email, phone, account and status history are for office staff and the Dean. A coordinator sees the shorter record."""
    return is_office(user)


def visible_programmes(user):
    """None when the person sees every programme (office staff, the Dean); else the set of programme ids they coordinate."""
    return None if is_office(user) else coordinator_programmes(user)


def adult_cutoff(today=None):
    """The date of birth of someone who turns 18 today: anyone born AFTER it is under 18. A 29 February is read as 28 February."""
    today = today or timezone.localdate()
    try:
        return today.replace(year=today.year - ADULT_AGE)
    except ValueError:
        return today.replace(year=today.year - ADULT_AGE, day=28)


def is_under_18(date_of_birth, today=None):
    """True when the date of birth says the person has not had their 18th birthday yet. No date of birth means "not known", so False."""
    return date_of_birth is not None and date_of_birth > adult_cutoff(today)


def plausible_birth_date(day, today=None):
    """True for a date that can be somebody's date of birth here: not in the future and not more than 100 years ago."""
    today = today or timezone.localdate()
    try:
        oldest = today.replace(year=today.year - 100)
    except ValueError:
        oldest = today.replace(year=today.year - 100, day=28)
    return oldest <= day <= today


def parse_birth_date(text):
    """A date of birth typed in an import, as a date. Accepts 2001-05-14 (with a time after it, as Excel writes it), 14/05/2001 and 14-05-2001.
    Raises ValueError for anything else."""
    text = (text or "").strip()
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.datetime.strptime(text[:10], pattern).date()
        except ValueError:
            continue
    raise ValueError(text)


def turns_18_on(date_of_birth):
    """The day the person turns 18 (a 29 February birthday counts from 1 March), or None without a date of birth."""
    if date_of_birth is None:
        return None
    try:
        return date_of_birth.replace(year=date_of_birth.year + ADULT_AGE)
    except ValueError:
        return datetime.date(date_of_birth.year + ADULT_AGE, 3, 1)
