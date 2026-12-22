"""Plugs Reports into the office portal: the dashboard, the programme overview and a
"needs attention" card on the office home page."""
from core.modules import FCBModule, NavItem, Widget, register


def _attention_card(request):
    from . import services

    attention = services.dashboard(request)["attention"]
    return {"attention": attention} if attention else None


@register
class AnalyticsModule(FCBModule):
    key = "analytics"
    title = "Reports"
    description = "Office and Dean dashboards across modules, with Excel exports, and a summary of their own programmes for programme coordinators."
    depends_on = ("core", "academics", "people")

    def nav_items(self):
        return [
            NavItem("Reports", "analytics:dashboard", "chart-column", "office", order=600, section="Reports"),
            NavItem("Programmes at a glance", "analytics:programmes", "layout-grid", "office", order=610, section="Reports", roles=("dean",)),
            NavItem("Programme summary", "analytics:my_programmes", "layout-grid", "faculty", order=530, section="Programme", roles=("programme_coordinator",)),
        ]

    def widgets(self):
        return [Widget("analytics/widgets/attention.html", "office", order=1, context=_attention_card, span=3)]
