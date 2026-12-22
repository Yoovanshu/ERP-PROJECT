"""What Placements add to Reports: the latest published figures per programme."""
from core.modules import Report


def _rows(request):
    from .models import PlacementSeason

    rows = PlacementSeason.objects.select_related("programme").order_by("programme__order", "-label")
    return [[s.programme.short_name, s.label, s.eligible, s.placed, s.placed_percent, s.median_ctc, s.average_ctc, s.highest_ctc,
             "Yes" if s.published else "No", "Yes" if s.is_demo else "No"] for s in rows]


def reports():
    return [Report("placements", "Placement seasons", "Figures per programme and season (aggregates only).",
                   ("Programme", "Season", "Took part", "Placed", "Placed %", "Median (lakh)", "Average (lakh)", "Highest (lakh)", "Published", "Demo"),
                   _rows, "Placements", named=False)]


def programme_facts(programme):
    from .models import PlacementSeason

    latest = PlacementSeason.objects.filter(programme=programme, published=True).order_by("-label").first()
    if latest is None:
        return []
    return [{"label": "Placed", "value": latest.placed_percent, "display": f"{latest.placed_percent}% ({latest.label})", "tone": "neem"},
            {"label": "Median package", "value": float(latest.median_ctc or 0), "display": f"₹{float(latest.median_ctc):g} lakh" if latest.median_ctc else "–",
             "tone": "lilac"}]
