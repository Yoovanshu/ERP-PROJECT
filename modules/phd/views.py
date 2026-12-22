"""Doctoral programme pages: the scholar's research journey, supervisors' scholars and sign-offs,
the coordinator's overview with report cycles and scheduling, and the public doctoral page."""
import datetime

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from core import audit
from core.exports import xlsx_response
from core.permissions import portal_view, require
from core.templatetags.core_tags import fulldate

from . import services
from .forms import CycleForm, ReportForm, ScheduleForm
from .models import Milestone, PhDAward, PhDScholar, Supervision

OVERVIEW_ROLES = ("phd_coordinator", "office_staff", "dean")


def _scholars():
    return PhDScholar.objects.select_related("student__batch", "student__user").prefetch_related(
        Prefetch("supervisions", queryset=Supervision.objects.select_related("faculty")), "milestones")


def _days_to(day):
    return (day - timezone.localdate()).days if day else None


def _url(name, *args):
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return ""


# --- the scholar -----------------------------------------------------------------------------------

@portal_view("student")
def mine(request):
    scholar = services.scholar_for(request.user)
    require(scholar is not None, "This page is for PhD scholars.")
    form = ReportForm()
    if request.method == "POST":
        milestone = get_object_or_404(Milestone, pk=request.POST.get("milestone"), scholar=scholar)
        form = ReportForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                services.submit_report(milestone, request.user, form.cleaned_data["report"], form.cleaned_data["summary"])
            except services.PhDProblem as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Submitted. Your supervisor has been asked to sign it off.")
                return redirect("phd:mine")
    scholar = _scholars().get(pk=scholar.pk)
    upcoming = services.next_milestone(scholar)
    reports = [m for m in scholar.milestones.all() if m.kind == "progress_report" and not m.is_done]
    history = [m for m in scholar.milestones.all() if m.is_done or m.status == "submitted"]
    registered = scholar.registration_date or scholar.student.joined_on
    days = _days_to(upcoming.when if upcoming else None)
    return render(request, "phd/mine.html", {
        "scholar": scholar, "journey": services.journey(scholar), "upcoming": upcoming, "days": days,
        "ring": max(4, min(100, round(100 - days * 100 / 180))) if days is not None and days >= 0 else 100,
        "reports": reports, "history": sorted(history, key=lambda m: m.signed_off_at or m.submitted_at or timezone.now(), reverse=True)[:8],
        "form": form, "years": round((timezone.localdate() - registered).days / 365.25, 1) if registered else None,
        "ethics_url": _url("grievance:ethics")})


# --- supervisors -----------------------------------------------------------------------------------

@portal_view("faculty")
def supervision(request):
    rows = list(_scholars().filter(pk__in=services.supervised_by(request.user)))
    for s in rows:
        s.next = services.next_milestone(s)
        s.to_sign = [m for m in s.milestones.all() if m.needs_sign_off]
        s.role = next((v.get_role_display() for v in s.supervisions.all() if v.faculty and v.faculty.user_id == request.user.id), "")
    rows.sort(key=lambda s: (not s.to_sign, s.student.full_name))
    return render(request, "phd/supervision.html", {"rows": rows, "waiting": sum(len(s.to_sign) for s in rows),
                                                    "coordinator": request.user.has_role(*services.COORDINATORS)})


@portal_view(("faculty", "office"))
def scholar(request, pk):
    item = get_object_or_404(_scholars(), pk=pk)
    require(services.can_see_status(request.user, item), "Only the scholar's supervisors and the PhD office can open this page.")
    coordinator = services.is_coordinator(request.user)
    supervisor = services.is_supervisor(request.user, item)
    reads = services.can_view(request.user, item)  # reports and notes; office staff and the Dean see status only
    form = ScheduleForm(initial={"is_public": False})
    if request.method == "POST":
        action = request.POST.get("action")
        if action in ("sign_off", "send_back") and not (supervisor or coordinator):
            raise PermissionDenied("Only a supervisor or the PhD coordinator signs off a report.")
        if action in ("complete", "schedule") and not coordinator:
            raise PermissionDenied("Only the PhD coordinator schedules and completes milestones.")
        milestone = Milestone.objects.filter(pk=request.POST.get("milestone"), scholar=item).first()
        try:
            if action == "sign_off" and milestone:
                services.sign_off(milestone, request.user, request.POST.get("note", ""))
                messages.success(request, "Signed off. The scholar and the PhD coordinator have been told.")
            elif action == "send_back" and milestone:
                services.send_back(milestone, request.user, request.POST.get("note", ""))
                messages.success(request, "Sent back with your note.")
            elif action == "complete" and milestone:
                services.complete(milestone, request.user, request.POST.get("outcome", ""))
                messages.success(request, "Viva recorded as held. The Dean now approves the award." if milestone.kind == "viva" else "Recorded as held.")
            elif action == "schedule":
                form = ScheduleForm(request.POST)
                if form.is_valid():
                    data = form.cleaned_data
                    m = services.schedule(item, data["kind"], form.when(), data["venue"], request.user, is_public=data["is_public"])
                    messages.success(request, f"{m.label} scheduled." + (" It is on the website now." if m.is_public else ""))
                else:
                    raise services.PhDProblem("Check the date, time and place.")
        except services.PhDProblem as exc:
            messages.error(request, str(exc))
        else:
            if action != "schedule" or form.is_valid():
                return redirect("phd:scholar", pk=item.pk)
    milestones = sorted(item.milestones.all(), key=lambda m: (m.when or datetime.date.max))
    awards = {a.milestone_id: a for a in PhDAward.objects.filter(scholar=item).order_by("created_at")}  # the latest request per viva wins
    return render(request, "phd/scholar.html", {
        "scholar": item, "journey": services.journey(item), "milestones": milestones, "coordinator": coordinator, "supervisor": supervisor,
        "reads": reads, "awards": awards, "form": form, "today": timezone.localdate(), "public_kinds": Milestone.PUBLIC_KINDS,
        "back": reverse("phd:office") if (coordinator or not supervisor) else reverse("phd:supervision")})


# --- the PhD office --------------------------------------------------------------------------------

@portal_view(("faculty", "office"), roles=OVERVIEW_ROLES)
def office(request):
    suggested = _next_cycle_date()
    coordinator = services.is_coordinator(request.user)
    if request.method == "POST":
        require(coordinator, "Only the PhD coordinator asks for progress reports.")
    cycle = CycleForm(request.POST or None, initial={"due_on": suggested}) if coordinator else None
    if request.method == "POST" and cycle.is_valid():
        try:
            made = services.open_report_cycle(cycle.cleaned_data["due_on"], request.user, cycle.cleaned_data["title"])
        except services.PhDProblem as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"Report asked from {made} scholar{'' if made == 1 else 's'}. Each got a notification.")
            return redirect("phd:office")
    stage, q = request.GET.get("stage", ""), request.GET.get("q", "").strip()
    rows = _scholars().order_by("student__full_name")
    if stage:
        rows = rows.filter(stage=stage)
    if q:
        rows = rows.filter(Q(student__full_name__icontains=q) | Q(tentative_title__icontains=q) | Q(research_area__icontains=q))
    rows = list(rows)
    for s in rows:
        s.next = services.next_milestone(s)
        s.to_sign = sum(1 for m in s.milestones.all() if m.needs_sign_off)
        s.late = sum(1 for m in s.milestones.all() if m.is_overdue)
    if request.GET.get("export") == "xlsx":
        audit.log("export", summary=f"Doctoral scholars ({len(rows)})", actor=request.user)
        return xlsx_response("phd-scholars", ["Scholar", "Batch", "Stage", "Research area", "Tentative title", "Supervisors", "Fellowship",
                                              "Next milestone", "Date", "Reports to sign off", "Overdue"],
                             [[s.student.full_name, s.student.batch.label, s.get_stage_display(), s.research_area, s.tentative_title,
                               [v.faculty.display_name if v.faculty_id else v.external_name for v in s.supervisions.all()], s.get_fellowship_display(),
                               s.next.label if s.next else "", s.next.when if s.next else None, s.to_sign, s.late] for s in rows], sheet="Scholars")
    stats = services.office_stats()
    total = sum(n for _, _, n in stats["by_stage"]) or 1
    events = Milestone.objects.filter(status="scheduled", scheduled_at__gte=timezone.now()).select_related("scholar__student").order_by("scheduled_at")[:6]
    return render(request, "phd/office.html", {
        "rows": rows, "stats": stats, "stage": stage, "q": q, "stages": PhDScholar.STAGES, "cycle": cycle, "events": events,
        "coordinator": coordinator,
        "bars": [(key, label, n, round(n * 100 / total)) for key, label, n in stats["by_stage"] if n], "load": services.supervisors_load()[:8],
        "suggested_label": fulldate(suggested), "today": timezone.localdate()})


def _next_cycle_date():
    """Reports are asked for twice a year; suggest the next 31 January or 31 July."""
    today = timezone.localdate()
    for day in (datetime.date(today.year, 1, 31), datetime.date(today.year, 7, 31), datetime.date(today.year + 1, 1, 31)):
        if day > today + datetime.timedelta(days=14):
            return day
    return datetime.date(today.year + 1, 7, 31)


# --- public --------------------------------------------------------------------------------------

def public(request):
    now = timezone.now()
    public_rows = Milestone.objects.filter(is_public=True).select_related("scholar__student").prefetch_related(
        Prefetch("scholar__supervisions", queryset=Supervision.objects.select_related("faculty")))
    upcoming = list(public_rows.filter(status="scheduled", scheduled_at__gte=now).order_by("scheduled_at"))
    recent = list(public_rows.filter(status="completed", scheduled_at__lt=now, scheduled_at__gte=now - datetime.timedelta(days=400))
                  .order_by("-scheduled_at")[:6])
    scholars = PhDScholar.objects.exclude(stage="awarded")
    areas = (scholars.exclude(research_area="").values_list("research_area").annotate(n=Count("id")).order_by("-n", "research_area")[:10])
    numbers = {"scholars": scholars.count(), "supervisors": Supervision.objects.filter(faculty__isnull=False).exclude(scholar__stage="awarded")
               .values("faculty").distinct().count(),
               "awarded": Milestone.objects.filter(kind="viva", status="completed", is_public=True, scheduled_at__gte=now - datetime.timedelta(days=5 * 365)).count(),
               "fellows": scholars.exclude(fellowship="none").count()}
    demo = any(m.scholar.is_demo for m in upcoming + recent) or scholars.filter(is_demo=True).exists()
    return render(request, "phd/public.html", {"upcoming": upcoming, "recent": recent, "areas": areas, "numbers": numbers, "demo": demo,
                                               "notices_url": _url("notices:list")})


def calendar_entry(request, pk):
    """An .ics file for one public seminar or viva, so visitors can add it to their calendar. The text comes from `ics.calendar_text`, which escapes every typed value."""
    from django.http import HttpResponse

    from .ics import calendar_text

    m = get_object_or_404(Milestone.objects.select_related("scholar__student"), pk=pk, is_public=True, scheduled_at__isnull=False)
    text = calendar_text(m, timezone.now())
    response = HttpResponse(text, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{m.get_kind_display().lower().replace(" ", "-")}-{fulldate(m.scheduled_at)[-4:]}.ics"'
    return response
