"""Timetable pages: my week (students and faculty), class actions, the draft builder, public grids.
Who may do what is `rules.py`; a refusal is a 403 page."""
import datetime

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.permissions import portal_view, require
from core.views import safe_next
from modules.academics.models import Section, TeachingGroup, Term, current_assignment_q
from modules.spaces.models import Venue
from modules.spaces.services import HallBlocked, HallTaken

from . import autofill, classes, rules, selectors, services
from .forms import EntryForm, ExtraClassForm, VersionForm
from .models import ClassSession, Period, TimetableEntry, TimetableVersion


def _posted_time(request, name):
    """A date and time typed on a form, or a TimetableProblem in plain words when it is missing or not a real time."""
    try:
        value = parse_datetime(request.POST.get(name, ""))
    except ValueError:
        value = None
    if value is None:
        raise services.TimetableProblem("Choose a start and an end time.")
    return value


def _posted_venue(request):
    """The hall chosen on a form, or a TimetableProblem when none, or one that does not exist, was sent."""
    try:
        return Venue.objects.get(pk=request.POST.get("venue", ""))
    except (Venue.DoesNotExist, ValidationError, ValueError) as exc:
        raise services.TimetableProblem("Choose a hall from the list.") from exc


def _week(request):
    try:
        day = datetime.date.fromisoformat(request.GET.get("week", ""))
    except ValueError:
        day = timezone.localdate()
    monday = selectors.monday_of(day)
    return monday, monday - datetime.timedelta(days=7), monday + datetime.timedelta(days=7)


@portal_view(("student", "faculty"))
def mine(request):
    monday, prev, nxt = _week(request)
    end = monday + datetime.timedelta(days=6)
    if request.portal == "faculty":
        faculty = getattr(request.user, "faculty", None)
        require(faculty is not None, "Your account is not linked to a faculty record yet.")
        sessions = selectors.sessions_for_faculty(faculty, monday, end)
    else:
        student = getattr(request.user, "student", None)
        require(student is not None, "Your account is not linked to a student record yet.")
        sessions = selectors.sessions_for_student(student, monday, end)
    changes = [s for s in sessions if s.status in ("cancelled", "rescheduled") or s.rescheduled_from_id or s.status == "extra"]
    return render(request, "timetable/mine.html", {
        "matrix": selectors.week_matrix(sessions, monday), "monday": monday, "prev": prev, "next": nxt,
        "changes": changes, "is_faculty": request.portal == "faculty",
    })


@portal_view(("faculty", "office"))
def session_detail(request, pk):
    session = get_object_or_404(ClassSession.objects.select_related("group__offering__course", "venue"), pk=pk)
    require(rules.can_change_class(request.user, session), "You do not teach this class.")
    if request.method == "POST":
        action = request.POST.get("action")
        note = request.POST.get("note", "").strip()
        try:
            if action == "cancel":
                classes.cancel(session, request.user, note)
                messages.success(request, "Class cancelled. Students have been told.")
            elif action == "move":
                classes.reschedule(session, _posted_time(request, "starts_at"), _posted_time(request, "ends_at"), _posted_venue(request), request.user, note)
                messages.success(request, "Class moved. Students have been told.")
        except (HallTaken, HallBlocked, services.TimetableProblem) as exc:
            messages.error(request, str(exc))
            return redirect("timetable:session", pk=pk)
        return redirect("timetable:mine")
    can_change = session.status in ("scheduled", "extra") and session.starts_at > timezone.now()
    slots = classes.suggest_slots(session.group, timezone.localdate(), days=10, user=request.user) if can_change else []
    return render(request, "timetable/session.html", {"session": session, "slots": slots, "can_change": can_change})


@portal_view("faculty")
def extra_class(request):
    faculty = getattr(request.user, "faculty", None)
    require(faculty is not None)
    term = Term.current()
    groups = TeachingGroup.objects.filter(current_assignment_q("assignments__"), assignments__faculty=faculty, offering__term=term).select_related("offering__course")
    form = ExtraClassForm(request.POST or request.GET or None, groups=groups)
    slots = []
    if form.is_valid():
        group = form.cleaned_data["group"]
        if request.method == "POST" and request.POST.get("starts_at"):
            try:
                classes.add_extra(group, _posted_time(request, "starts_at"), _posted_time(request, "ends_at"), _posted_venue(request), request.user,
                                  form.cleaned_data["note"])
                messages.success(request, "Extra class added. Students have been told.")
                return redirect("timetable:mine")
            except (HallTaken, HallBlocked, services.TimetableProblem) as exc:
                messages.error(request, str(exc))
        slots = classes.suggest_slots(group, timezone.localdate(), days=10, user=request.user)
    return render(request, "timetable/extra.html", {"form": form, "slots": slots})


# --- the draft builder ---------------------------------------------------------------

BUILDERS = ("office_staff", "dean", "programme_coordinator")


@portal_view(("office", "faculty"), roles=BUILDERS)
def versions(request):
    term = Term.current()
    user = request.user
    rows = [v for v in TimetableVersion.objects.filter(term=term).select_related("programme").prefetch_related("entries")
            if rules.can_see_version(user, v)]
    can_create = rules.is_office_staff(user) or bool(rules.coordinator_programmes(user))
    if request.method == "POST":
        require(can_create, "You cannot start a timetable draft.")
    form = VersionForm(request.POST or None, initial={"effective_from": term.starts_on if term else None}, user=user)
    form.fields["copy_from"].queryset = TimetableVersion.objects.filter(pk__in=[v.pk for v in rows])
    if request.method == "POST" and form.is_valid():
        version = services.create_version(term, form.cleaned_data["label"], form.cleaned_data["effective_from"], form.cleaned_data["copy_from"],
                                          user, programme=form.cleaned_data["programme"], notes=form.cleaned_data["notes"])
        messages.success(request, "Draft created.")
        return redirect("timetable:version", pk=version.pk)
    return render(request, "timetable/versions.html", {"rows": rows, "form": form, "term": term, "can_create": can_create})


def _view_filter(request, version):
    mode = request.GET.get("by", "section")
    entries = version.entries.select_related("group__offering__course", "group__offering__programme", "venue", "period").prefetch_related("faculty", "group__sections")
    options, chosen = [], None
    if mode == "venue":
        options = list(Venue.objects.filter(is_active=True))
        chosen = next((v for v in options if str(v.pk) == request.GET.get("id")), options[0] if options else None)
        entries = entries.filter(venue=chosen)
    elif mode == "faculty":
        from modules.people.models import Faculty

        options = list(Faculty.objects.filter(timetable_entries__version=version).distinct())
        chosen = next((f for f in options if str(f.pk) == request.GET.get("id")), options[0] if options else None)
        entries = entries.filter(faculty=chosen)
    else:
        mode = "section"
        options = list(Section.objects.filter(batch__status="active").select_related("batch__programme"))
        chosen = next((s for s in options if str(s.pk) == request.GET.get("id")), options[0] if options else None)
        entries = entries.filter(group__sections=chosen) | entries.filter(group__memberships__student__section=chosen)
        entries = entries.distinct()
    return mode, options, chosen, entries


@portal_view(("office", "faculty"), roles=BUILDERS)
def version(request, pk):
    version = get_object_or_404(TimetableVersion.objects.select_related("programme"), pk=pk)
    require(rules.can_see_version(request.user, version), "This draft belongs to another programme.")
    mode, options, chosen, entries = _view_filter(request, version)
    shown = rules.visible_programmes(request.user)
    if shown is not None:  # a coordinator reads only their own programmes' classes
        entries = entries.filter(group__offering__programme_id__in=shown)
    facts = services.GroupFacts()
    problems = {}
    if version.status == "draft":
        for entry in entries:
            found = services.entry_problems(version, entry.weekday, entry.period, entry.group, entry.venue, exclude=entry, facts=facts)
            if found:
                problems[entry.id] = found
    return render(request, "timetable/version.html", {
        "version": version, "matrix": selectors.entry_matrix(version, entries), "mode": mode, "options": options,
        "chosen": chosen, "problems": problems, "entry_count": entries.count(),
        "can_edit": rules.can_edit_draft(request.user, version),
        "can_publish": version.status == "draft" and rules.can_publish(request.user),
    })


@portal_view(("office", "faculty"), roles=BUILDERS)
def entry_new(request, pk):
    version = get_object_or_404(TimetableVersion, pk=pk, status="draft")
    require(rules.can_edit_draft(request.user, version), "You cannot change this draft.")
    weekday = int(request.GET.get("weekday") or request.POST.get("weekday"))
    period = get_object_or_404(Period, pk=request.GET.get("period") or request.POST.get("period"))
    form = EntryForm(request.POST or None, groups=rules.editable_groups(request.user, version))
    problems = []
    if request.method == "POST" and form.is_valid():
        entry, problems = services.add_entry(version, weekday, period, form.cleaned_data["group"], form.cleaned_data["venue"],
                                             request.user, force=form.cleaned_data["force"])
        if entry:
            response = render(request, "timetable/partials/entry_saved.html", {"entry": entry})
            response["HX-Refresh"] = "true"
            messages.success(request, "Class placed.")
            return response
    return render(request, "timetable/partials/entry_form.html", {"form": form, "version": version, "weekday": weekday,
                                                                   "period": period, "problems": problems,
                                                                   "can_force": rules.is_office_staff(request.user)})


@portal_view(("office", "faculty"), roles=BUILDERS)
def entry_remove(request, pk, entry_pk):
    entry = get_object_or_404(TimetableEntry.objects.select_related("version", "group"), pk=entry_pk, version_id=pk, version__status="draft")
    require(rules.can_edit_draft(request.user, entry.version), "You cannot change this draft.")
    if request.method == "POST":
        services.remove_entry(entry, request.user)
        messages.success(request, "Removed from the draft.")
    return redirect(safe_next(request, "timetable:versions"))  # only an address on this site: a posted `next` of another site is ignored


@portal_view("office")
def version_fill(request, pk):
    version = get_object_or_404(TimetableVersion, pk=pk, status="draft")
    require(rules.can_publish(request.user), "Only the office fills a timetable.")
    if request.method == "POST":
        placed, unplaced = autofill.auto_fill(version, user=request.user)
        text = f"{placed} classes are in place."
        if unplaced:
            text += f" {len(unplaced)} could not fit; add them by hand."
        messages.success(request, text)
    return redirect("timetable:version", pk=pk)


@portal_view("office")
def version_publish(request, pk):
    version = get_object_or_404(TimetableVersion, pk=pk)
    require(rules.can_publish(request.user), "Only the office publishes a timetable.")
    if request.method == "POST":
        count, warnings = services.publish(version, request.user)
        messages.success(request, f"Published. {count} dated classes created.")
        for warning in warnings[:3]:
            messages.warning(request, warning)
    return redirect("timetable:version", pk=pk)


# --- public ---------------------------------------------------------------------

def public(request):
    monday, prev, nxt = _week(request)
    end = monday + datetime.timedelta(days=6)
    sections = list(Section.objects.filter(batch__status="active", batch__programme__has_timetable=True).select_related("batch__programme"))
    venues = list(Venue.objects.filter(is_active=True))
    by = request.GET.get("by", "section")
    chosen = None
    if by == "hall":
        chosen = next((v for v in venues if str(v.pk) == request.GET.get("id")), venues[0] if venues else None)
        sessions = selectors.sessions_for_venue(chosen, monday, end) if chosen else []
    else:
        by = "section"
        chosen = next((s for s in sections if str(s.pk) == request.GET.get("id")), sections[0] if sections else None)
        sessions = selectors.sessions_for_section(chosen, monday, end) if chosen else []
    return render(request, "timetable/public.html", {"matrix": selectors.week_matrix(sessions, monday), "sections": sections,
                                                     "venues": venues, "by": by, "chosen": chosen, "monday": monday,
                                                     "prev": prev, "next": nxt})
