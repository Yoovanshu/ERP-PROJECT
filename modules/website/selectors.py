"""Data for the home page. Every block is guarded, so a module that is switched
off (or has no data yet) simply leaves its section out."""
import re

from django.utils import timezone

TONE_TEXT = {"marigold": "ink", "neem": "ink", "sky": "ink", "bougainvillea": "white", "lilac": "white"}


def _safe(fn, default):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - one missing module must never break the home page
        return default


def _board():
    from modules.spaces.services import now_and_next

    return now_and_next()


def _programmes():
    from modules.academics.models import Programme

    rows = []
    for p in Programme.objects.filter(is_active=True, level__in=["pg", "doctoral"]).order_by("order"):
        rows.append({"obj": p, "text": TONE_TEXT.get(p.colour, "ink")})
    return rows


def _notices():
    from modules.notices.models import Notice

    now = timezone.now()
    return list(Notice.objects.filter(is_public=True, publish_at__lte=now).exclude(expire_at__lt=now).order_by("-pinned", "-publish_at")[:5])


def _events():
    """Upcoming events for the public home page: live pages with no view restriction (a page made private in /cms/ is not listed)."""
    from .models import EventPage

    today = timezone.localdate()
    upcoming = list(EventPage.objects.live().public().filter(ends_on__gte=today).order_by("-featured", "starts_on")[:4])
    return upcoming


def _cycles():
    from .models import AdmissionCyclePage

    return list(AdmissionCyclePage.objects.live().public().order_by("-first_published_at")[:3])


def _faculty():
    from modules.people.models import Faculty

    return list(Faculty.objects.filter(is_public=True, is_demo=False).exclude(user__is_active=False).order_by("sort_order"))


def _journal():
    from .models import JournalIndexPage, JournalIssue

    return {"issue": JournalIssue.objects.order_by("-is_latest", "-volume", "-issue").first(),
            "page": JournalIndexPage.objects.live().first()}


def _mosaic():
    """This week's timetable as tiles: 6 days x 4 periods x up to 4 parallel classes."""
    from modules.academics.models import Term
    from modules.timetable.models import Period, TimetableEntry

    term = Term.current()
    periods = list(Period.objects.order_by("order"))
    entries = TimetableEntry.objects.filter(version__term=term, version__status="published").select_related("group__offering__programme")
    slots = {}
    for e in entries:
        slots.setdefault((e.weekday, e.period_id), []).append(e.group.colour)
    columns = []
    for day in range(1, 7):
        tiles = []
        for period in periods:
            tones = slots.get((day, period.id), [])[:4]
            tiles += tones + [""] * (4 - len(tones))
        columns.append(tiles)
    return columns if entries else []


def hero_lines(title):
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", title or "") if p.strip()]
    return parts or [title]


def home_context(request):
    page = getattr(request, "_home_page", None)
    now = timezone.localtime()
    return {
        "now": now,
        "board": _safe(_board, []),
        "programmes": _safe(_programmes, []),
        "latest_notices": _safe(_notices, []),
        "events": _safe(_events, []),
        "cycles": _safe(_cycles, []),
        "faculty": (faculty := _safe(_faculty, [])),
        "faculty_rows": [faculty[0::2], faculty[1::2]] if faculty else [],
        "journal": _safe(_journal, {}),
        "mosaic": _safe(_mosaic, []),
        "page_obj": page,
    }
