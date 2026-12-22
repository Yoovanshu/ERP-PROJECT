"""Electives: students rank options; coordinators and the office run windows, allocation and publishing."""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core import audit
from core.exports import xlsx_response
from core.permissions import portal_view, require

from . import rules, services, windows as lifecycle
from .forms import WindowForm
from .models import ElectiveAllocation, ElectiveOption, ElectivePreference, ElectiveWindow

MANAGERS = ("programme_coordinator", "office_staff", "dean")


def _student(request):
    student = getattr(request.user, "student", None)
    require(student is not None, "Your account is not linked to a student record yet.")
    return student


# --- students ----------------------------------------------------------------------------------

@portal_view("student")
def mine(request):
    student = _student(request)
    rows = []
    for window in services.windows_for(student):
        pref = ElectivePreference.objects.filter(window=window, student=student).first()
        mine = ElectiveAllocation.objects.filter(window=window, student=student).select_related("option__offering__course")
        rows.append({"window": window, "pref": pref, "open": services.is_open(window), "allocations": list(mine)})
    diploma = services.diploma_progress(student) if student.student_type_id == "MCOM" else None
    return render(request, "electives/mine.html", {"rows": rows, "diploma": diploma, "student": student})


@portal_view("student")
def rank(request, pk):
    student = _student(request)
    window = get_object_or_404(ElectiveWindow, pk=pk)
    require(services.students_for(window).filter(pk=student.pk).exists(), "This elective window is for another batch.")
    options = services.options_for(window, student)
    pref = ElectivePreference.objects.filter(window=window, student=student).first()
    if request.method == "POST":
        try:
            services.save_preferences(window, student, request.POST.getlist("rank"), request.user)
            messages.success(request, "Preferences saved. You can change them until the window closes.")
            return redirect("electives:mine")
        except services.ElectiveProblem as exc:
            messages.error(request, str(exc))
    demand = services.demand(window)
    data = [{"id": str(o.pk), "title": o.offering.course.title, "code": o.offering.course.code, "capacity": o.capacity,
             "spec": o.offering.course.specialisation.name if o.offering.course.specialisation_id else "",
             "first": demand.get(str(o.pk), {}).get("first", 0)} for o in options]
    return render(request, "electives/rank.html", {
        "window": window, "open": services.is_open(window), "options_data": data, "chosen": pref.rankings if pref else [],
        "pref": pref, "diploma": services.diploma_progress(student) if student.student_type_id == "MCOM" else None})


# --- coordinators, office and the Dean ---------------------------------------------------------------

@portal_view(("office", "faculty"), roles=MANAGERS)
def windows(request):
    rows = ElectiveWindow.objects.select_related("term", "programme").prefetch_related("batches").order_by("-opens_at")
    rows = [w for w in rows if rules.can_view(request.user, w)]
    for w in rows:
        w.eligible = services.students_for(w).count()
        w.ranked = w.preferences.filter(submitted_at__isnull=False).count()
    return render(request, "electives/windows.html", {"rows": rows, "now": timezone.now(), "can_create": rules.can_create(request.user)})


@portal_view(("office", "faculty"), roles=MANAGERS)
def window_form(request, pk=None):
    window = get_object_or_404(ElectiveWindow, pk=pk) if pk else None
    require(rules.can_manage(request.user, window) if window else rules.can_create(request.user), "You cannot change this elective window.")
    before = lifecycle.snapshot(window)
    form = WindowForm(request.POST or None, instance=window, user=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            saved = lifecycle.save_window(form, request.user, before)
        except services.ElectiveProblem as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Saved.")
            return redirect("electives:window", pk=saved.pk)
    return render(request, "electives/window_form.html", {"form": form, "window": window})


def _act(request, item, action):
    """Run one POSTed action on a window. Raises PermissionDenied (a 403 page) or ElectiveProblem (shown as a message)."""
    if action in ("open", "close"):
        lifecycle.change_status(item, action, request.user)
        messages.success(request, "Open. Students can rank their choices now." if action == "open" else "Closed. Run the allocation when ready.")
    elif action == "allocate":
        result = services.allocate(item, request.user)
        messages.success(request, f"{result['placed']} places given, {result['first_choice']} as a first choice.")
    elif action == "publish":
        messages.success(request, f"Published. {services.publish(item, request.user)} places are now in timetables and registers.")
    elif action == "move":
        allocation = get_object_or_404(ElectiveAllocation, pk=request.POST.get("allocation"), window=item)
        services.move(allocation, get_object_or_404(ElectiveOption, pk=request.POST.get("option"), window=item), request.user)
        messages.success(request, f"{allocation.student.full_name} moved.")


@portal_view(("office", "faculty"), roles=MANAGERS)
def window(request, pk):
    item = get_object_or_404(ElectiveWindow.objects.select_related("term", "programme"), pk=pk)
    require(rules.can_view(request.user, item), "This window belongs to another programme.")
    manage = rules.can_manage(request.user, item)
    if request.method == "POST":
        require(manage, "Only the programme coordinator and the office run an elective window.")
        try:
            _act(request, item, request.POST.get("action"))
        except services.ElectiveProblem as exc:
            messages.error(request, str(exc))
        return redirect("electives:window", pk=pk)
    options = list(item.options.select_related("offering__course", "offering__course__specialisation"))
    demand = services.demand(item)
    allocations = list(item.allocations.select_related("student__programme", "student__batch__programme", "option__offering__course").order_by("student__full_name"))
    if request.GET.get("export"):
        audit.log("export", item, summary=f"Exported elective allocation for {item}", actor=request.user)
        return xlsx_response("electives", ["Name", "Roll number", "Programme", "Batch", "Elective", "Course code", "Choice", "How"],
                             ([a.student.full_name, a.student.exam_roll_no, a.student.programme.short_name, a.student.batch.label,
                               a.option.offering.course.title, a.option.offering.course.code, a.rank_given or "Not ranked", a.get_method_display()]
                              for a in allocations), sheet="Electives")
    by_option = {o.pk: [] for o in options}
    for a in allocations:
        by_option.setdefault(a.option_id, []).append(a)
    eligible = services.students_for(item).count()
    ranked = item.preferences.filter(submitted_at__isnull=False).count()
    return render(request, "electives/window.html", {
        "window": item, "open": services.is_open(item), "eligible": eligible, "ranked": ranked,
        "rows": [{"option": o, "demand": demand.get(str(o.pk), {"first": 0, "any": 0}), "placed": by_option.get(o.pk, [])} for o in options],
        "chart": [{"label": o.offering.course.title[:38], "value": demand.get(str(o.pk), {}).get("first", 0), "tone": item.colour} for o in options],
        "first_choice": len({a.student_id for a in allocations if a.rank_given == 1}), "placed_students": len({a.student_id for a in allocations}),
        "seats": sum(o.capacity for o in options), "allocations": allocations, "options": options, "manage": manage,
        "not_ranked": list(services.students_for(item).exclude(pk__in=item.preferences.filter(submitted_at__isnull=False).values("student_id"))[:40])})
