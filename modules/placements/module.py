"""Plugs Placements into the office portal and the public site search, with demo data."""
from django.urls import reverse

from core.modules import FCBModule, NavItem, SearchResult, register


def _drafts(user):
    from .models import PlacementSeason

    return PlacementSeason.objects.filter(published=False).count() or None


@register
class PlacementsModule(FCBModule):
    key = "placements"
    title = "Placements"
    description = "Season figures per programme, recruiters and public charts. Aggregates only, never individual offers."
    depends_on = ("core", "academics")

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def nav_items(self):
        return [NavItem("Placements", "placements:office", "briefcase", "office", order=150, section="Records", badge=_drafts)]

    def events_emitted(self):
        return ["placements.published"]

    def public_search(self, query):
        words = {"placement", "placements", "package", "ctc", "recruiter", "recruiters", "salary", "jobs"}
        if any(w in query.lower() for w in words):
            return [SearchResult("Placements", reverse("placements:public"), "Placements",
                                 "Students placed, packages, sectors and recruiters for each programme.", "marigold")]
        return []

    def seed_demo(self, ctx):
        from .seed import seed_demo

        return seed_demo(ctx)

    # Reports (see modules/<key>/reports.py and core.modules.Kpi / Report)
    def reports(self):
        from .reports import reports

        return reports()

    def programme_facts(self, programme):
        from .reports import programme_facts

        return programme_facts(programme)
