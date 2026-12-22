"""Internal assessment pages: the student's marks, the teacher's courses and marks grid, the instructor's release
controls and the coordinator's lock and unlock. Rules live in rules.py and services.py; a refusal is a 403 page."""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from core import audit
from core.exports import xlsx_response
from core.permissions import is_office, portal_view, require
from modules.academics.models import CourseOffering, Term
from modules.academics.selectors import groups_for_faculty, groups_for_student

from . import rules, selectors, services
from .models import AssessmentComponent, MarkLock


@portal_view("student")
def mine(request):
    student = getattr(request.user, "student", None)
    require(student is not None, "Your account is not linked to a student record yet.")
    cards = list(selectors.student_views(student, groups_for_student(student)).values())
    cards.sort(key=lambda c: (not c["rows"], c["offering"].course.code))
    return render(request, "assessments/mine.html", {"cards": cards, "internal_max": services.internal_max()})


@portal_view("faculty")
def teaching(request):
    faculty = getattr(request.user, "faculty", None)
    require(faculty is not None, "Your account is not linked to a faculty record yet.")
    offerings = {g.offering_id: g.offering for g in groups_for_faculty(faculty)}
    return render(request, "assessments/teaching.html", {"rows": selectors.statuses(offerings.values())})


@portal_view(("office", "faculty"), roles=("programme_coordinator", "office_staff", "dean"))
def office(request):
    term = Term.current()
    offerings = CourseOffering.objects.filter(term=term).select_related("course", "programme").order_by("programme__order", "course__code")
    rows = selectors.statuses(o for o in offerings if is_office(request.user) or rules.coordinates(request.user, o))
    return render(request, "assessments/office.html", {"rows": rows, "term": term, "office_view": is_office(request.user)})


def _cells(post):
    cells = {}
    for key, value in post.items():
        if key.startswith("m_"):
            _, student_id, component_id = key.split("_", 2)
            cells[(student_id, component_id)] = value
    return cells


def _act(request, item, action):
    """Run one POSTed action. Returns nothing; raises PermissionDenied (403) or MarksProblem (shown as a message)."""
    user, post = request.user, request.POST
    if action == "component":
        component = item.components.filter(pk=post.get("component")).first() if post.get("component") else None
        services.save_component(item, user, post.get("name", ""), post.get("max_marks") or 0, post.get("weight") or 0, component)
        messages.success(request, "Component saved.")
    elif action == "release":
        component = get_object_or_404(AssessmentComponent, pk=post.get("component"), offering=item)
        released = services.release(component, user)
        messages.success(request, "Released. Students can see these marks now." if released else "Already released to your groups.")
    elif action == "grid":
        messages.success(request, f"Saved. {services.save_grid(item, user, _cells(post))} marks changed.")
    elif action == "lock":
        services.lock(item, user, post.get("note", ""))
        messages.success(request, "Locked. Students see their final internal marks.")
    elif action == "unlock":
        services.unlock(item, user, post.get("reason", ""))
        messages.success(request, "Unlocked for corrections.")


@portal_view(("faculty", "office"))
def offering(request, pk):
    item = get_object_or_404(CourseOffering.objects.select_related("course", "programme", "term"), pk=pk)
    require(rules.can_open(request.user, item), "This is not one of your courses.")
    if request.method == "POST":
        try:
            _act(request, item, request.POST.get("action"))
        except services.MarksProblem as exc:
            messages.error(request, str(exc))
        except (ValueError, ArithmeticError):
            messages.error(request, "Enter numbers for maximum marks and weight.")
        return redirect("assessments:offering", pk=pk)
    components, rows = selectors.grid(item, request.user)
    if request.GET.get("export"):
        require(rules.can_export(request.user, item), "You cannot download these marks.")
        audit.log("export", item, summary=f"Exported internal marks for {item}", actor=request.user)
        header = ["Examination roll number", "DU enrolment number", "Name"] + [f"{c.name} ({c.max_marks})" for c in components] + [f"Internal ({services.internal_max()})"]
        return xlsx_response(f"internal-marks-{item.course.code}", header, (
            [r["student"].exam_roll_no, r["student"].du_enrolment_no, r["student"].full_name]
            + [("AB" if m.absent else m.marks) if (m := r["marks"].get(c.pk)) else "" for c in components] + [r["total"]]
            for r in rows), sheet="Internal marks")
    teacher, coordinator = rules.teaches(request.user, item), rules.can_lock(request.user, item)
    locked = services.is_locked(item)
    return render(request, "assessments/offering.html", {
        "item": item, "component_rows": selectors.component_rows(item, request.user), "rows": rows, "components": components, "locked": locked,
        "teacher": teacher, "coordinator": coordinator, "weights": sum(c.weight for c in components), "internal_max": services.internal_max(),
        "can_components": rules.can_set_components(request.user, item), "can_enter": any(r["editable"] for r in rows) and not locked,
        "can_export": rules.can_export(request.user, item), "office_view": not rules.sees_draft_marks(request.user, item),
        "history": MarkLock.objects.filter(offering=item).select_related("locked_by", "unlocked_by") if rules.sees_draft_marks(request.user, item) else []})
