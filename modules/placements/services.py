"""Placement figures: seasons per programme (aggregates only, never individual offers), sector
shares, recruiters, and publishing to the website after a check.

Two people are needed for public figures (docs/security/permission-matrix.md): office staff enter a draft (`drafted_by`, the person
who last changed the figures), and a DIFFERENT person, another office staff member or the Dean, publishes it. Both are audited.

Events: "placements.published" (season_id).
"""
import re
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.db import transaction

from core import audit, events

from .models import PlacementSeason, Recruiter


class PlacementProblem(Exception):
    """A readable reason a season cannot be saved or published."""


class NotAllowed(PermissionDenied, PlacementProblem):
    """The person may not do this. A page shows it as 403; code may catch it as PermissionDenied or as PlacementProblem."""


def can_draft(user):
    """Office staff enter and change figures."""
    return bool(user and user.is_authenticated and user.has_role("office_staff"))


def can_publish(user, season):
    """Office staff or the Dean publish, but never the person who drafted (last changed) the figures."""
    if not (user and user.is_authenticated and user.has_role("office_staff", "dean")):
        return False
    return season.drafted_by_id is None or season.drafted_by_id != user.id


def snapshot(season):
    """The figures of a season as plain text, for the before and after of an audit entry."""
    if season is None:
        return {}
    values = {"programme": season.programme.short_name, "label": season.label, "eligible": season.eligible, "placed": season.placed,
              "median_ctc": season.median_ctc, "average_ctc": season.average_ctc, "highest_ctc": season.highest_ctc, "notes": season.notes,
              "sectors": "; ".join(f"{r['name']} {r['share']:g}" for r in season.sectors or []), "is_demo": season.is_demo,
              "published": season.published}
    return {k: ("" if v is None else str(v)) for k, v in values.items()}


def parse_sectors(text):
    """One sector per line with its share in percent: "Consulting 24" or "Consulting: 24%".
    Returns [{"name", "share"}]. Shares must add up to 100 or less."""
    rows = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        match = re.match(r"^(.*?)[\s:,-]+(\d+(?:\.\d+)?)\s*%?$", line)
        if not match or not match.group(1).strip():
            raise PlacementProblem(f"Could not read “{line}”. Write the sector, then its share, like: Consulting 24")
        rows.append({"name": match.group(1).strip(), "share": float(match.group(2))})
    if sum(r["share"] for r in rows) > 100.5:
        raise PlacementProblem("The sector shares add up to more than 100.")
    return rows


def sectors_text(rows):
    return "\n".join(f"{r['name']} {r['share']:g}" for r in rows or [])


def parse_recruiters(text):
    """Recruiter names, one per line or separated by commas. Optional sector after a colon: "Acme: Consulting"."""
    names = []
    for part in re.split(r"[\n,]+", text or ""):
        part = part.strip()
        if part:
            name, _, sector = part.partition(":")
            names.append((name.strip()[:120], sector.strip()[:80]))
    return names


def check(season):
    """Reasons the figures do not add up (a list, empty when they are fine)."""
    problems = []
    if season.placed > season.eligible:
        problems.append("More students placed than took part.")
    ctcs = [season.median_ctc, season.average_ctc, season.highest_ctc]
    if all(v is not None for v in ctcs) and not (season.median_ctc <= season.highest_ctc and season.average_ctc <= season.highest_ctc):
        problems.append("The highest package is lower than the median or the average.")
    if any(v is not None and v < 0 for v in ctcs):
        problems.append("Packages cannot be negative.")
    return problems


@transaction.atomic
def save_season(season, user, sectors_text_value="", recruiters_text_value=""):
    """Save the figures, sectors and recruiters of a season. Published seasons go back to draft
    when their numbers change, so the website only ever shows checked figures.

    Office staff only (NotAllowed otherwise). The person saving becomes `drafted_by`, so they cannot publish these figures.
    The audit entry holds what changed, before and after."""
    if not can_draft(user):
        raise NotAllowed("Only office staff enter placement figures. Another person publishes them.")
    existing = PlacementSeason.objects.filter(pk=season.pk).select_related("programme").first()
    before = snapshot(existing)
    season.sectors = parse_sectors(sectors_text_value)
    problems = check(season)
    if problems:
        raise PlacementProblem(" ".join(problems))
    creating = existing is None
    if not creating and season.published:
        season.published = False
    season.drafted_by = user
    season.save()
    names = parse_recruiters(recruiters_text_value)
    recruiters = []
    for name, sector in names:
        recruiter, made = Recruiter.objects.get_or_create(name=name, defaults={"sector": sector})
        if sector and not made and recruiter.sector != sector:
            recruiter.sector = sector
            recruiter.save(update_fields=["sector", "updated_at"])
        recruiters.append(recruiter)
    season.recruiters.set(recruiters)
    after = snapshot(season)
    changed = {k: v for k, v in after.items() if creating or before.get(k) != v}
    audit.log("create" if creating else "update", season, summary=f"Placement figures {season} drafted", actor=user,
              changes={"before": {k: before.get(k, "") for k in changed} if not creating else {}, "after": {**changed, "drafted_by": user.full_name}})
    return season


def publish(season, user):
    """Put the season on the website. Publishes "placements.published".

    Office staff or the Dean, and never the person who drafted the figures (NotAllowed). The audit entry names both people."""
    if not can_publish(user, season):
        if season.drafted_by_id is not None and season.drafted_by_id == user.id:
            raise NotAllowed("You entered these figures, so someone else publishes them: another member of the office, or the Dean.")
        raise NotAllowed("Only office staff or the Dean publish placement figures.")
    problems = check(season)
    if problems:
        raise PlacementProblem(" ".join(problems))
    if not season.eligible:
        raise PlacementProblem("Enter how many students took part before publishing.")
    season.published, season.approved_by = True, user
    season.save(update_fields=["published", "approved_by", "updated_at"])
    drafter = season.drafted_by.full_name if season.drafted_by_id else "not recorded"
    audit.log("approve", season, summary=f"Placement figures {season} published", actor=user,
              changes={"before": {"published": False, "drafted_by": drafter}, "after": {"published": True, "drafted_by": drafter, "published_by": user.full_name}})
    events.publish("placements.published", season_id=str(season.id))
    return season


def unpublish(season, user):
    """Take a season off the website. Office staff or the Dean."""
    if not (user and user.is_authenticated and user.has_role("office_staff", "dean")):
        raise NotAllowed("Only office staff or the Dean take placement figures off the website.")
    season.published = False
    season.save(update_fields=["published", "updated_at"])
    audit.log("update", season, summary=f"Placement figures {season} taken off the website", actor=user,
              changes={"before": {"published": True}, "after": {"published": False}})


def programme_stories():
    """Everything the public page needs, one entry per programme with published figures."""
    seasons = PlacementSeason.objects.filter(published=True).select_related("programme").prefetch_related("recruiters").order_by("programme__order", "label")
    stories = {}
    for s in seasons:
        stories.setdefault(s.programme_id, {"programme": s.programme, "seasons": []})["seasons"].append(s)
    result = []
    for story in stories.values():
        history = story["seasons"][-5:]
        latest = history[-1]
        previous = history[-2] if len(history) > 1 else None
        result.append({
            "programme": story["programme"], "latest": latest, "history": history,
            "placed_rows": [{"label": s.label, "value": s.placed_percent, "display": f"{s.placed_percent}%", "tone": story["programme"].colour}
                            for s in history],
            "median_rows": [{"label": s.label, "value": float(s.median_ctc or 0), "display": f"{float(s.median_ctc or 0):g}", "tone": "lilac"} for s in history],
            "sectors": [{"label": r["name"], "value": r["share"], "display": f"{r['share']:g}%", "tone": tone}
                        for r, tone in zip(latest.sectors, ["sky", "bougainvillea", "marigold", "neem", "lilac", "line", "ink"])],
            "recruiters": list(latest.recruiters.all()),
            "median_change": _change(previous.median_ctc, latest.median_ctc) if previous else None,
            "is_demo": any(s.is_demo for s in history),
        })
    return result


def _change(before, after):
    if before in (None, 0) or after is None:
        return None
    return round(float((Decimal(after) - Decimal(before)) * 100 / Decimal(before)), 1)
