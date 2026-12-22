"""Hall booking pages: find and request a hall, my requests, approvals, bodies, student life."""
import datetime

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core import approvals
from core.models import StoredFile
from core.permissions import is_office, portal_view, require
from modules.people.models import Student
from modules.spaces.models import Venue
from modules.spaces.services import HallBlocked, HallTaken

from . import services
from .forms import BodyForm, FindForm, ReportForm, RequestForm
from .models import BodyMembership, BookingRequest, StudentBody

BOOKERS = ("office_bearer", "faculty", "office_staff")


@portal_view(("student", "faculty", "office"), roles=BOOKERS)
def book(request):
    find = FindForm(request.GET or None, initial={"date": timezone.localdate() + datetime.timedelta(days=2)})
    faculty = request.portal in ("faculty", "office")  # faculty and office staff book for themselves; students book for their body
    bodies = services.bodies_for(request.user)
    results, window = [], None
    if find.is_valid():
        window = find.window()
        results = services.find_halls(request.user, *window, find.cleaned_data["attendance"], find.cleaned_data["facilities"])
    chosen = None
    form = None
    if request.GET.get("venue") and window:
        chosen = get_object_or_404(Venue, pk=request.GET["venue"])
        form = RequestForm(request.POST or None, bodies=bodies, faculty=faculty)
        if request.method == "POST" and form.is_valid():
            data = form.cleaned_data
            try:
                booking = services.request_booking(
                    request.user, chosen, *window, data["title"], data["description"], data["kind"], data["body"],
                    find.cleaned_data["attendance"], data["equipment"], form.guest_rows(), data["public_listing"])
                messages.success(request, f"Requested. {chosen.name} is held for you while it is approved." if booking.status == "pending" else "Booked.")
                return redirect("bookings:mine")
            except (services.BookingProblem, HallTaken, HallBlocked) as exc:
                messages.error(request, str(exc))
    return render(request, "bookings/book.html", {"find": find, "results": results, "window": window, "chosen": chosen,
                                                  "form": form, "bodies": bodies, "faculty": faculty})


@portal_view(("student", "faculty", "office"), roles=BOOKERS)
def mine(request):
    rows = BookingRequest.objects.filter(Q(requester=request.user) | Q(body__in=services.bodies_for(request.user))).select_related("venue", "body").distinct()
    return render(request, "bookings/mine.html", {"rows": rows[:60], "now": timezone.now()})


@portal_view(("student", "faculty", "office"))
def detail(request, pk):
    booking = get_object_or_404(BookingRequest.objects.select_related("venue", "body", "requester"), pk=pk)
    mine = booking.requester_id == request.user.id or booking.body in services.bodies_for(request.user)
    require(mine or is_office(request.user) or approvals.can_act(request.user, booking) or services.advises(request.user, booking.body),
            "This request belongs to someone else.")
    report_form = ReportForm(request.POST or None, request.FILES or None)
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "cancel":
                services.cancel(booking, request.user)
                messages.success(request, "Cancelled. The hall is free again.")
            elif action == "report" and report_form.is_valid():
                photos = [StoredFile.from_upload(report_form.cleaned_data["photos"], owner=request.user)] if report_form.cleaned_data.get("photos") else []
                services.submit_report(booking, request.user, report_form.cleaned_data["attendance"], report_form.cleaned_data["summary"], photos)
                messages.success(request, "Report saved. Thank you.")
            elif action == "report":
                messages.error(request, "The report was not saved. " + " ".join(error for errors in report_form.errors.values() for error in errors))
        except services.BookingProblem as exc:
            messages.error(request, str(exc))
        return redirect("bookings:detail", pk=pk)
    return render(request, "bookings/detail.html", {"b": booking, "mine": mine, "report_form": report_form,
                                                    "can_act": approvals.can_act(request.user, booking),
                                                    "past": booking.ends_at < timezone.now()})


@portal_view(("faculty", "office"), roles=("faculty_advisor", "office_staff", "dean"))
def approvals_inbox(request):
    waiting = approvals.waiting_for(request.user, BookingRequest.objects.filter(status="pending").select_related("venue", "body", "requester").order_by("starts_at"))
    return render(request, "bookings/approvals.html", {"waiting": waiting})


@portal_view(("faculty", "office"), roles=("faculty_advisor", "office_staff", "dean"))
def decide(request, pk):
    booking = get_object_or_404(BookingRequest, pk=pk)
    result, error = approvals.decide_from_post(request, booking)
    booking.refresh_from_db()
    if request.htmx:
        response = render(request, "bookings/partials/approval_row.html", {"b": booking, "result": result, "error": error, "done": True})
        response["HX-Trigger"] = '{"toast": {"message": "%s", "kind": "%s"}}' % (error or approvals.RESULT_WORDS.get(result, "Saved"), "error" if error else "success")
        return response
    messages.success(request, approvals.RESULT_WORDS.get(result, "Saved")) if not error else messages.error(request, error)
    return redirect("bookings:approvals")


@portal_view("office")
def office_list(request):
    rows = BookingRequest.objects.select_related("venue", "body", "requester")
    status, body, q = request.GET.get("status", ""), request.GET.get("body", ""), request.GET.get("q", "").strip()
    if status:
        rows = rows.filter(status=status)
    if body:
        rows = rows.filter(body_id=body)
    if q:
        rows = rows.filter(Q(title__icontains=q) | Q(ref_no__icontains=q))
    page = Paginator(rows.order_by("-starts_at"), 30).get_page(request.GET.get("page"))
    return render(request, "bookings/office.html", {"page": page, "status": status, "body": body, "q": q,
                                                    "statuses": BookingRequest.STATUSES, "bodies": StudentBody.objects.all(),
                                                    "waiting": approvals.waiting_for(request.user, BookingRequest.objects.filter(status="pending"))})


@portal_view("office")
def bodies(request):
    form = BodyForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        body = form.save()
        if body.faculty_advisor:
            services.set_advisor(body, body.faculty_advisor, request.user)
        messages.success(request, f"{body.name} added.")
        return redirect("bookings:body", pk=body.pk)
    return render(request, "bookings/bodies.html", {"rows": StudentBody.objects.select_related("faculty_advisor").prefetch_related("memberships"), "form": form})


@portal_view("office")
def body_detail(request, pk):
    body = get_object_or_404(StudentBody, pk=pk)
    old_advisor = body.faculty_advisor
    form = BodyForm(request.POST or None, instance=body)
    if request.method == "POST":
        action = request.POST.get("action")
        try:  # giving or ending a role follows the role rules (nobody changes their own roles)
            if action == "member":
                student = get_object_or_404(Student, pk=request.POST.get("student"))
                services.add_member(body, student, request.POST.get("position", "member"), request.user)
                messages.success(request, f"{student} added.")
            elif action == "end":
                services.end_membership(get_object_or_404(BodyMembership, pk=request.POST.get("membership"), body=body), request.user)
                messages.success(request, "Membership ended.")
            elif form.is_valid():
                saved = form.save()
                if saved.faculty_advisor != old_advisor:
                    saved.faculty_advisor = old_advisor
                    services.set_advisor(saved, form.cleaned_data["faculty_advisor"], request.user)
                messages.success(request, "Saved.")
        except PermissionDenied as exc:
            messages.error(request, str(exc))
        return redirect("bookings:body", pk=pk)
    members = body.memberships.select_related("student__programme", "student__batch__programme").filter(until__isnull=True)
    candidates = Student.objects.filter(status="active").exclude(id__in=members.values("student_id")).select_related("programme", "batch")
    if body.programmes.exists():
        candidates = candidates.filter(programme__in=body.programmes.all())
    return render(request, "bookings/body.html", {"body": body, "form": form, "members": members, "candidates": candidates[:400],
                                                  "positions": BodyMembership.POSITIONS,
                                                  "bookings": body.bookings.order_by("-starts_at")[:10]})


def student_life(request):
    upcoming = BookingRequest.objects.filter(status="approved", public_listing=True, starts_at__gte=timezone.now()).select_related("body", "venue").order_by("starts_at")[:12]
    return render(request, "bookings/student_life.html", {"bodies": StudentBody.objects.filter(is_public=True).select_related("faculty_advisor"),
                                                          "upcoming": upcoming})
