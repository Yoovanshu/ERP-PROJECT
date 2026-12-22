"""Demo student bodies (fictional descriptions) and hall requests in every state.
Bookings are placed in the evening or on Saturday afternoon so they never meet a class."""
import datetime

from django.utils import timezone

from core import approvals
from modules.people.models import Student
from modules.spaces.models import Venue
from modules.spaces.services import HallTaken

from . import services
from .models import BookingRequest, EventReport, StudentBody

BODIES = [
    ("Analytics Committee", "committee", ["mba-ba"], "marigold", "Runs analytics workshops, case competitions and the MBA (BA) newsletter."),
    ("Consulting Cell", "cell", [], "sky", "Case-solving sessions, consulting competitions and talks with practitioners."),
    ("Finance and Investment Cell", "cell", [], "neem", "Market discussions, valuation workshops and a student-run mock portfolio."),
    ("Student Development Cell", "cell", [], "lilac", "Mentoring, skill workshops and preparation for placements."),
    ("Placement Team, MBA (IB)", "placement_team", ["mba-ib"], "sky", "Coordinates recruiters, pre-placement talks and interview days."),
    ("M.Com Council", "council", ["mcom"], "neem", "The elected student council of the M.Com programme."),
    ("Drishti Editorial Board", "club", [], "bougainvillea", "Edits and publishes Drishti, the department's student magazine."),
    ("Cultural Committee", "committee", [], "bougainvillea", "Festivals, farewells and the department's cultural evenings."),
]


def _at(day, hhmm):
    hour, minute = map(int, hhmm.split(":"))
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, minute)))


def _next_weekday(start, weekday):
    return start + datetime.timedelta(days=(weekday - start.isoweekday()) % 7 or 7)


def _book(user, body, title, day, start, end, attendance, kind="event", public=False, description=""):
    for venue in Venue.objects.filter(is_active=True, capacity__gte=attendance).order_by("capacity"):
        try:
            return services.request_booking(user, venue, _at(day, start), _at(day, end), title, description, kind, body,
                                            attendance, ["projector", "mic"], [], public)
        except (HallTaken, services.BookingProblem):
            continue
    return None


def seed_demo(ctx):
    if StudentBody.objects.exists():
        return "Student bodies already present"
    students = ctx.get("students", [])
    demo_faculty = ctx.get("demo_faculty", [])
    meera = ctx["persona_faculty"]["faculty"]
    aarav = ctx["persona_students"]["student"]
    office = ctx["users"]["office"]
    bodies = []
    for i, (name, kind, codes, tone, text) in enumerate(BODIES):
        body = StudentBody.objects.create(name=name, kind=kind, tone=tone, description=text, is_demo=True)
        if codes:
            from modules.academics.models import Programme

            body.programmes.set(Programme.objects.filter(code__in=codes))
        advisor = meera if name == "Analytics Committee" else demo_faculty[(i * 3 + 2) % len(demo_faculty)]
        services.set_advisor(body, advisor)
        pool = [s for s in students if not codes or s.programme.code in codes and s.batch.label == "2025-27"]
        for j, student in enumerate(pool[:6]):
            if student.pk == aarav.pk:
                continue
            services.add_member(body, student, "co_convenor" if j == 0 else "member")
        bodies.append(body)
    analytics = bodies[0]
    services.add_member(analytics, aarav, "convenor")
    aarav.user.clear_role_cache()

    today = timezone.localdate()
    saturday = _next_weekday(today, 6)
    wednesday = _next_weekday(today, 3)
    thursday = _next_weekday(today, 4)
    # 1. Waiting for Meera (advisor step).
    _book(aarav.user, analytics, "Tableau for beginners: hands-on workshop", thursday, "17:15", "19:15", 60, "workshop",
          description="Two-hour workshop for first-year MBA students. The committee brings its own laptops.")
    # 2. Advisor approved, waiting for the office.
    b = _book(aarav.user, analytics, "Data Viz Sprint", saturday, "13:30", "16:30", 45, "event", True,
              "A three-hour visualisation competition with a public showcase at the end.")
    if b:
        approvals.decide(meera.user, b, "approve", "Good plan.")
    # 3. Fully approved, public.
    finance = bodies[2]
    bearer = finance.memberships.filter(position="co_convenor").first()
    if bearer and bearer.student.user_id:
        bearer.student.user.clear_role_cache()
        b = _book(bearer.student.user, finance, "Budget 2027 expectations: panel discussion", wednesday, "17:15", "19:00", 70, "event", True)
        if b:
            approvals.decide(finance.faculty_advisor.user or meera.user, b, "approve", "") if finance.faculty_advisor and finance.faculty_advisor.user_id else None
            b.refresh_from_db()
            if b.status == "pending":
                b.current_step = 2
                b.save(update_fields=["current_step"])
            approvals.decide(office, b, "approve", "")
    # 4. Sent back.
    consulting = bodies[1]
    bearer = consulting.memberships.filter(position="co_convenor").first()
    if bearer and bearer.student.user_id:
        bearer.student.user.clear_role_cache()
        b = _book(bearer.student.user, consulting, "Case night", _next_weekday(today, 5), "17:30", "20:30", 50)
        if b:
            b.current_step = 2
            b.save(update_fields=["current_step"])
            approvals.decide(office, b, "return", "Please end by 19:30; the building closes early on Fridays.")
    # 5. A past approved event with a report.
    past_day = today - datetime.timedelta(days=(today.isoweekday() + 1) % 7 + 1)
    past = BookingRequest.objects.create(
        ref_no="BK-DEMO-0001", requester=aarav.user, body=analytics, kind="workshop", title="SQL for analysts: weekend workshop",
        description="A weekend workshop on SQL for analysis.", expected_attendance=80, venue=Venue.objects.order_by("-capacity").first(),
        starts_at=_at(past_day, "14:00"), ends_at=_at(past_day, "17:00"), status="approved", decided_at=timezone.now(), public_listing=True)
    EventReport.objects.create(booking=past, actual_attendance=74, summary="Seventy-four students attended and finished the practice exercises.", submitted_by=aarav.user)
    ctx["bodies"] = bodies
    return f"{len(bodies)} demo bodies, {BookingRequest.objects.count()} hall requests"
