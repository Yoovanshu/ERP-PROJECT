"""Plugs Hall bookings into the portals."""
from django.utils import timezone

from core import scopes
from core.modules import FCBModule, NavItem, Widget, register


def _waiting_count(user):
    from core.approvals import waiting_for

    from .models import BookingRequest

    return len(waiting_for(user, BookingRequest.objects.filter(status="pending")))


def _my_requests(request):
    from django.db.models import Q

    from .models import BookingRequest
    from .services import bodies_for

    if not request.user.has_role("office_bearer", "faculty"):
        return None
    rows = BookingRequest.objects.filter(Q(requester=request.user) | Q(body__in=bodies_for(request.user))).select_related("venue").distinct().order_by("-created_at")[:4]
    return {"rows": rows}


def _waiting(request):
    from core.approvals import waiting_for

    from .models import BookingRequest

    rows = waiting_for(request.user, BookingRequest.objects.filter(status="pending").select_related("venue", "body"))
    return {"rows": rows[:4]} if rows else None


def _office(request):
    from core.approvals import waiting_for
    from modules.spaces.services import day_bounds

    from .models import BookingRequest

    start, end = day_bounds(timezone.localdate())
    today = BookingRequest.objects.filter(status="approved", starts_at__lt=end, ends_at__gt=start).select_related("venue", "body")
    return {"waiting": len(waiting_for(request.user, BookingRequest.objects.filter(status="pending"))), "today": list(today)}


@scopes.provide("student_body")
def body_choices():
    """Student bodies a role can be limited to in Settings (an office bearer or a faculty advisor of one body). Core checks that an
    id given for the scope type "student_body" is one of these."""
    from .models import StudentBody

    return [(str(b.id), b.name) for b in StudentBody.objects.order_by("name")]


@register
class BookingsModule(FCBModule):
    key = "bookings"
    title = "Hall bookings"
    description = "Student bodies, hall requests with temporary holds, approvals and event reports."
    depends_on = ("core", "academics", "people", "spaces", "timetable")

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def nav_items(self):
        return [
            NavItem("Book a hall", "bookings:mine", "door-open", "student", order=330, section="Requests", roles=("office_bearer",)),
            NavItem("Book a hall", "bookings:mine", "door-open", "faculty", order=300, section="Requests"),
            NavItem("Book a hall", "bookings:mine", "door-open", "office", order=405, section="Campus", roles=("office_staff",)),
            NavItem("Hall approvals", "bookings:approvals", "inbox", "faculty", order=310, section="Requests", roles=("faculty_advisor",), badge=_waiting_count),
            NavItem("Bookings", "bookings:office", "calendar-check", "office", order=410, section="Campus", badge=_waiting_count),
            NavItem("Student bodies", "bookings:bodies", "users-round", "office", order=420, section="Campus"),
        ]

    def widgets(self):
        return [
            Widget("bookings/widgets/requests.html", "student", order=40, context=_my_requests),
            Widget("bookings/widgets/waiting.html", "faculty", order=20, context=_waiting, tone="marigold"),
            Widget("bookings/widgets/office.html", "office", order=20, context=_office),
        ]

    def events_emitted(self):
        return ["booking.requested", "booking.approved", "booking.rejected", "booking.returned", "booking.cancelled", "booking.expired"]

    def scheduled_jobs(self):
        from .services import expire_holds

        return [expire_holds]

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
