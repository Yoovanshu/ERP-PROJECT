"""Fill a draft automatically: place every teaching group of the term a few times a week without clashes.

Only office staff may fill a draft (`rules.can_publish`). A draft of one programme is filled with that programme's groups only.
"""
from collections import defaultdict

from django.core.exceptions import PermissionDenied
from django.db import transaction

from core import audit
from modules.academics.models import TeachingGroup
from modules.spaces.models import Venue

from . import rules
from .models import Period, TimetableEntry
from .services import TEACHING_KINDS, GroupFacts


def _slot_order(seed):
    """Weekday and period pairs, rotated per group so classes spread across the week.
    Saturdays only use the morning periods."""
    periods = list(Period.objects.order_by("order"))
    days = [1, 2, 3, 4, 5]
    shift = seed % len(days)
    days = days[shift:] + days[:shift] + [6]
    slots = []
    for day in days:
        usable = periods[:2] if day == 6 else periods
        rotated = usable[seed % len(usable):] + usable[:seed % len(usable)]
        slots += [(day, p) for p in rotated]
    return slots


@transaction.atomic
def auto_fill(version, per_week=2, groups=None, pins=None, user=None):
    """Place every group of the term `per_week` times without clashes.

    `pins` is an optional list of (group, weekday, period) placed first (used by the demo seed). Only office staff may fill a draft
    (PermissionDenied otherwise; `user=None` is a seed or a server command). A programme draft is filled with that programme's groups only.
    Returns (placed_count, unplaced_groups). Writes the audit log.
    """
    if user is not None and not rules.can_publish(user):
        raise PermissionDenied("Only the office fills a timetable automatically.")
    if version.status != "draft":
        raise ValueError("Only drafts can be edited.")
    groups = list(groups if groups is not None else TeachingGroup.objects.filter(offering__term=version.term))
    if version.programme_id:
        groups = [g for g in groups if g.offering.programme_id == version.programme_id]
    facts = GroupFacts(groups)
    venues = list(Venue.objects.filter(is_active=True, kind__in=TEACHING_KINDS).order_by("capacity", "order"))
    hall_busy, fac_busy, stu_busy, sec_busy = defaultdict(set), defaultdict(set), defaultdict(set), defaultdict(set)
    count = defaultdict(int)
    days_used = defaultdict(set)
    home_hall = {}

    def occupy(group, day, period, venue):
        key = (day, period.id)
        hall_busy[key].add(venue.id)
        fac_busy[key] |= facts.faculty(group)
        stu_busy[key] |= facts.students(group)
        sec_busy[key] |= facts.sections(group)
        count[group.id] += 1
        days_used[group.id].add(day)

    for entry in version.entries.select_related("period", "venue", "group"):
        if entry.venue:
            occupy(entry.group, entry.weekday, entry.period, entry.venue)

    def fits(group, day, period):
        key = (day, period.id)
        return not (facts.faculty(group) & fac_busy[key] or facts.students(group) & stu_busy[key]
                    or facts.sections(group) & sec_busy[key])

    def pick_hall(group, day, period):
        size = max(len(facts.students(group)), 1)
        key = (day, period.id)
        section_ids = sorted(facts.sections(group))
        preferred = home_hall.get(section_ids[0]) if section_ids else None
        options = ([preferred] if preferred else []) + venues
        for venue in options:
            if venue and venue.id not in hall_busy[key] and venue.capacity >= size:
                return venue
        return None

    def place(group, day, period):
        venue = pick_hall(group, day, period)
        if venue is None:
            return False
        entry = TimetableEntry.objects.create(version=version, weekday=day, period=period, group=group, venue=venue)
        entry.faculty.set(list(facts.faculty(group)))
        occupy(group, day, period, venue)
        for section_id in facts.sections(group):
            home_hall.setdefault(section_id, venue)
        return True

    for group, day, period in pins or []:
        if fits(group, day, period):
            place(group, day, period)

    unplaced = []
    ordered = sorted(groups, key=lambda g: (-len(facts.students(g)), str(g.id)))
    for index, group in enumerate(ordered):
        for day, period in _slot_order(index * 3 + 1):
            if count[group.id] >= per_week:
                break
            if day in days_used[group.id] or not fits(group, day, period):
                continue
            place(group, day, period)
        if count[group.id] < per_week:
            unplaced.append(group)
    audit.log("update", version, actor=user, summary=f"Timetable filled automatically: {version.label}",
              changes={"before": None, "after": {"classes_in_draft": version.entries.count(), "not_placed": len(unplaced)}})
    return sum(count.values()), unplaced
