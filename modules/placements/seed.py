"""Illustrative placement figures and fictional recruiters (is_demo=True on every season), so the
public page and its charts can be shown. They are not the department's results: the public page
says so while any demo season is published. Recruiter names are invented."""
from decimal import Decimal

from .models import PlacementSeason, Recruiter

SEASONS = ["2022-23", "2023-24", "2024-25", "2025-26"]
# programme code -> one row per season: took part, placed, median, average, highest (lakh a year)
FIGURES = {
    "mba-ba": [(54, 50, "15.2", "16.4", "26.0"), (56, 53, "16.1", "17.3", "28.5"), (57, 54, "16.9", "18.0", "29.4"), (58, 56, "17.8", "19.2", "31.0")],
    "mba-ib": [(50, 49, "18.9", "20.1", "33.0"), (51, 50, "19.8", "21.4", "35.2"), (52, 51, "20.6", "22.3", "36.8"), (52, 51, "21.5", "23.0", "38.0")],
    "mba-hrd": [(46, 43, "13.1", "13.9", "21.0"), (47, 45, "13.8", "14.6", "22.4"), (48, 46, "14.6", "15.3", "23.0"), (48, 46, "15.2", "16.0", "24.0")],
    "mcom": [(84, 55, "7.2", "7.8", "12.0"), (88, 60, "7.6", "8.2", "12.8"), (90, 64, "8.1", "8.7", "13.5"), (92, 66, "8.5", "9.1", "14.0")],
}
SECTORS = {
    "mba-ba": [("Analytics", 30), ("Banking and finance", 22), ("Technology", 20), ("Consulting", 16), ("E-commerce", 8), ("Others", 4)],
    "mba-ib": [("Banking and finance", 26), ("Consulting", 22), ("Trade and supply chain", 18), ("Technology", 14), ("Consumer goods", 12), ("Others", 8)],
    "mba-hrd": [("HR consulting", 28), ("Technology", 20), ("Consumer goods", 18), ("Banking and finance", 14), ("Manufacturing", 12), ("Others", 8)],
    "mcom": [("Banking and finance", 34), ("Audit and tax", 30), ("Analytics", 12), ("Teaching and research", 10), ("Others", 14)],
}
# invented names, sector
RECRUITERS = [
    ("Quanta Lane Analytics", "Analytics"), ("Northstar Data Labs", "Analytics"), ("Tessera Insights", "Analytics"),
    ("Banyan Ridge Capital", "Banking and finance"), ("Harbourline Bank", "Banking and finance"), ("Kestrel Wealth", "Banking and finance"),
    ("Peacock Payments", "Banking and finance"), ("Saffron Street Consulting", "Consulting"), ("Meridian Advisory", "Consulting"),
    ("Crescent Partners", "Consulting"), ("Lotus Cloud Systems", "Technology"), ("Indigo Grid Technologies", "Technology"),
    ("Brightloom Software", "Technology"), ("Monsoon Foods", "Consumer goods"), ("Chaiwala Brands", "Consumer goods"),
    ("Silkroute Logistics", "Trade and supply chain"), ("Bluewave Shipping", "Trade and supply chain"), ("Deccan Exports House", "Trade and supply chain"),
    ("Talentbridge Consulting", "HR consulting"), ("PeopleFirst Advisory", "HR consulting"), ("Ironleaf Industries", "Manufacturing"),
    ("Ledgerwise Associates", "Audit and tax"), ("Taxwise Partners", "Audit and tax"), ("Cartfield Commerce", "E-commerce"),
]
TAKES = {  # which recruiters come to which programme (by sector)
    "mba-ba": {"Analytics", "Banking and finance", "Technology", "Consulting", "E-commerce"},
    "mba-ib": {"Banking and finance", "Consulting", "Trade and supply chain", "Technology", "Consumer goods"},
    "mba-hrd": {"HR consulting", "Technology", "Consumer goods", "Banking and finance", "Manufacturing"},
    "mcom": {"Banking and finance", "Audit and tax", "Analytics"},
}


def seed_demo(ctx):
    if PlacementSeason.objects.exists():
        return "Placement figures already present"
    from modules.academics.models import Programme

    office = ctx.get("users", {}).get("office")
    recruiters = [Recruiter.objects.get_or_create(name=name, defaults={"sector": sector})[0] for name, sector in RECRUITERS]
    made = 0
    for code, rows in FIGURES.items():
        programme = Programme.objects.filter(code=code).first()
        if programme is None:
            continue
        for label, (eligible, placed, median, average, highest) in zip(SEASONS, rows):
            latest = label == SEASONS[-1]
            season = PlacementSeason.objects.create(
                programme=programme, label=label, eligible=eligible, placed=placed, median_ctc=Decimal(median), average_ctc=Decimal(average),
                highest_ctc=Decimal(highest), sectors=[{"name": n, "share": s} for n, s in SECTORS[code]], published=True, is_demo=True,
                approved_by=office, notes="Final placements, counted on 30 June 2026." if latest else "")
            chosen = [r for r in recruiters if r.sector in TAKES[code]]
            season.recruiters.set(chosen if latest else chosen[: max(3, len(chosen) - 3)])
            made += 1
    return f"{made} demo placement seasons, {len(recruiters)} invented recruiters"
