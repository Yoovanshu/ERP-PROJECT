"""Academics pages: public programme pages, My subjects, My teaching, office structure tools."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core import audit
from core.modules import registry
from core.permissions import portal_view, require

from . import access, selectors, services
from .forms import BatchForm, CalendarEventForm, CourseForm
from .models import CalendarEvent, Course, Programme, Section, TeachingGroup, Term, current_assignments_prefetch


# --- public -----------------------------------------------------------------------

def programmes(request):
    rows = Programme.objects.filter(is_active=True).order_by("order")
    return render(request, "academics/programmes.html", {"programmes": rows})


def programme_detail(request, code):
    programme = get_object_or_404(Programme, code=code, is_active=True)
    structure = selectors.programme_structure(programme)
    return render(request, "academics/programme_detail.html", {
        "programme": programme,
        "structure": structure,
        "core_count": sum(len(rows) for _, rows in structure["semesters"]),
        "elective_count": sum(len(rows) for _, rows in structure["baskets"]),
        "coordinators": selectors.coordinators(programme),
        "others": Programme.objects.filter(is_active=True).exclude(pk=programme.pk).order_by("order"),
    })


# --- student and faculty ---------------------------------------------------------------

@portal_view("student")
def my_subjects(request):
    student = getattr(request.user, "student", None)
    require(student is not None, "Your account is not linked to a student record yet.")
    groups = list(selectors.groups_for_student(student))
    facts_by_group = {group.pk: [] for group in groups}
    for module in registry.enabled():  # each module answers for all the subjects at once (FCBModule.subject_facts_for)
        try:
            for group_id, facts in module.subject_facts_for(student, groups).items():
                facts_by_group[group_id] += facts
        except Exception:  # noqa: BLE001 - one module failing must not hide the subjects
            continue
    cards = [{"group": group, "course": group.offering.course, "facts": facts_by_group[group.pk],
              "faculty": [a.faculty for a in group.assignments.all()]} for group in groups]
    return render(request, "academics/my_subjects.html", {"cards": cards, "student": student, "term": Term.current()})


@portal_view("faculty")
def my_teaching(request):
    faculty = getattr(request.user, "faculty", None)
    require(faculty is not None, "Your account is not linked to a faculty record yet.")
    groups = list(selectors.groups_for_faculty(faculty))
    for group in groups:
        group.size = len(group.student_ids())
    open_id = request.GET.get("roster")
    roster_group = next((g for g in groups if str(g.pk) == open_id), None)
    if request.htmx and roster_group:
        return render(request, "academics/partials/roster.html", {"group": roster_group, "students": roster_group.students()})
    return render(request, "academics/my_teaching.html", {"groups": groups, "term": Term.current()})


# --- office staff change, the Dean reads --------------------------------------------------------

def _can_edit(request):
    """Only office staff change the academic structure. The Dean reads the same pages."""
    return access.is_office_staff(request.user)


@portal_view("office")
def structure(request):
    if request.method == "POST":
        require(_can_edit(request), "Only the office changes the academic structure.")
        action = request.POST.get("action")
        if action == "current_term":
            services.set_current_term(get_object_or_404(Term, pk=request.POST.get("term")), request.user)
            messages.success(request, "Current term changed.")
        elif action == "promote":
            changed = services.promote_batches(request.user)
            messages.success(request, f"{len(changed)} batch{'es' if len(changed) != 1 else ''} moved to alumni.")
        elif action == "batch":
            form = BatchForm(request.POST)
            if form.is_valid():
                messages.success(request, f"{services.add_batch(form, request.user)} added.")
            else:
                messages.error(request, "Check the batch details and try again.")
        return redirect("academics:structure")
    counts = dict(Section.objects.annotate(n=Count("students", filter=Q(students__status="active"))).values_list("id", "n"))
    return render(request, "academics/structure.html", {
        "programmes": selectors.structure_overview(), "counts": counts, "terms": Term.objects.select_related("academic_year"),
        "promotion": services.promotion_preview(), "batch_form": BatchForm(), "can_edit": _can_edit(request),
    })


@portal_view("office")
def courses(request):
    rows = Course.objects.all().select_related("specialisation")
    q, kind, programme = request.GET.get("q", "").strip(), request.GET.get("type", ""), request.GET.get("programme", "")
    if q:
        rows = rows.filter(Q(code__icontains=q) | Q(title__icontains=q))
    if kind:
        rows = rows.filter(course_type=kind)
    if programme:
        rows = rows.filter(placements__programme__code=programme).distinct()
    page = Paginator(rows, 40).get_page(request.GET.get("page"))
    context = {"page": page, "q": q, "kind": kind, "programme": programme, "types": Course.TYPES,
               "programmes": Programme.objects.filter(is_active=True)}
    if request.htmx and request.GET.get("partial"):
        return render(request, "academics/partials/course_rows.html", context)
    return render(request, "academics/courses.html", context)


@portal_view("office")
def course_edit(request, pk):
    course = get_object_or_404(Course, pk=pk)
    form = CourseForm(request.POST or None, instance=course)
    if request.method == "POST":
        require(_can_edit(request), "Only the office changes the course catalogue.")
        if form.is_valid():
            changes = services.form_changes(form)
            form.save()
            audit.log("update", course, summary=f"Course {course.code} changed", actor=request.user, changes=changes)
            messages.success(request, f"{course.code} saved.")
            return redirect("academics:courses")
    elif not _can_edit(request):
        for field in form.fields.values():
            field.disabled = True
    return render(request, "academics/course_form.html", {"form": form, "course": course, "can_edit": _can_edit(request)})


@portal_view("office")
def offerings(request):
    term = Term.current()
    if request.method == "POST":
        require(_can_edit(request), "Only the office assigns teachers and creates classes.")
        action = request.POST.get("action")
        if action == "from_structure":
            made_offerings, made_groups = services.create_offerings_from_structure(term, request.user)
            messages.success(request, f"{made_offerings} new offerings and {made_groups} new class groups.")
        elif action == "assign":
            group = get_object_or_404(TeachingGroup, pk=request.POST.get("group"))
            from modules.people.models import Faculty

            if request.POST.get("faculty"):
                faculty = get_object_or_404(Faculty.objects.exclude(user__is_active=False), pk=request.POST.get("faculty"))
                services.assign_teacher(group, faculty, request.user)
            else:
                faculty = None
                services.remove_teacher(group, request.user)
            if request.htmx:
                return render(request, "academics/partials/assign_done.html", {"group": group, "faculty": faculty})
            messages.success(request, "Teacher assigned." if faculty else "Teacher removed.")
        return redirect("academics:offerings")
    from modules.people.models import Faculty

    groups = (TeachingGroup.objects.filter(offering__term=term).select_related("offering__course", "offering__programme")
              .prefetch_related(current_assignments_prefetch(), "sections").order_by("offering__programme__order", "offering__course__code"))
    by_programme = {}
    for group in groups:
        key = group.offering.programme.short_name if group.offering.programme else "Shared electives"
        by_programme.setdefault(key, []).append(group)
    return render(request, "academics/offerings.html", {"term": term, "by_programme": by_programme, "can_edit": _can_edit(request),
                                                        "faculty": Faculty.objects.exclude(user__is_active=False).order_by("is_demo", "sort_order", "full_name")})  # a leaver is not offered


@portal_view("office")
def calendar(request, pk=None):
    event = get_object_or_404(CalendarEvent, pk=pk) if pk else None
    form = CalendarEventForm(request.POST or None, instance=event)
    if request.method == "POST":
        require(_can_edit(request), "Only the office changes the academic calendar.")
        if form.is_valid():
            changes = services.form_changes(form)
            saved = form.save()
            audit.log("update" if event else "create", saved, actor=request.user, changes={"before": changes["before"] if event else None, "after": changes["after"]})
            messages.success(request, f"{saved.title} saved.")
            return redirect("academics:calendar")
    months = {}
    for row in CalendarEvent.objects.filter(ends_on__gte=timezone.localdate().replace(day=1)).order_by("starts_on"):
        months.setdefault(row.starts_on.strftime("%B %Y"), []).append(row)
    return render(request, "academics/calendar.html", {"form": form, "event": event, "months": months, "can_edit": _can_edit(request)})
