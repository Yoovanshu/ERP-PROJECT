"""Plugs Halls into the platform: office pages, the live board widget, demo halls."""
from core import scopes
from core.modules import FCBModule, NavItem, Widget, register


def _halls_today(request):
    from .selectors import today_summary

    return today_summary()


@scopes.provide("venue")
def venue_choices():
    """Halls a role can be limited to in Settings (a step of an approval chain can then ask for the person responsible for the hall).
    Core checks that an id given for the scope type "venue" is one of these."""
    from .models import Venue

    return [(str(v.id), v.name if v.is_active else f"{v.name} (not in use)") for v in Venue.objects.order_by("order", "name")]


@register
class SpacesModule(FCBModule):
    key = "spaces"
    title = "Halls and rooms"
    description = "Venues, facilities, the occupancy table (no double booking) and the live campus board."
    depends_on = ("core",)

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def nav_items(self):
        return [NavItem("Halls", "spaces:halls", "door-open", "office", order=400, section="Campus")]

    def widgets(self):
        return [Widget("spaces/widgets/halls_today.html", "office", order=30, context=_halls_today, span=1)]

    def events_emitted(self):
        return ["hall.reserved", "hall.released"]

    def seed_demo(self, ctx):
        from .seed import seed_demo

        return seed_demo(ctx)

    # Reports (see modules/<key>/reports.py and core.modules.Kpi / Report)
    def kpis(self, request):
        from .reports import kpis

        return kpis(request)

    def reports(self):
        from .reports import reports

        return reports()
