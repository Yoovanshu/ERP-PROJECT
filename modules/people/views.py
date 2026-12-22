"""People pages: public faculty directory and profiles, student master, import, faculty records.
Who may see and change what is `rules.py`; a refusal is a 403 page."""

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse

from core import audit
from core.permissions import portal_view, require
from modules.academics.models import Batch, Programme, Section, Term

from . import rules, services
from .forms import FacultyForm, MyProfileForm, StaffForm, StatusForm, read_only
from .models import Faculty, Staff, Student


# --- public -----------------------------------------------------------------------

def _public_faculty():
    return Faculty.objects.filter(is_public=True, is_demo=False).exclude(user__is_active=False)  # a leaver is not listed as a current teacher


def directory(request):
    rows = _public_faculty()
    q, area, designation = request.GET.get("q", "").strip(), request.GET.get("area", ""), request.GET.get("designation", "")
    if q:
        rows = rows.filter(Q(full_name__icontains=q) | Q(role_note__icontains=q) | Q(areas__icontains=q))
    if area:
        rows = rows.filter(areas__icontains=area)
    if designation:
        rows = rows.filter(designation=designation)
    rows = list(rows.order_by("sort_order"))
    filtered = bool(q or area or designation)
    leaders = [] if filtered else [f for f in rows if f.is_dean or f.role_note]
    others = rows if filtered else [f for f in rows if f not in leaders]
    areas = sorted({a for f in _public_faculty() for a in (f.areas or [])})
    context = {"leaders": leaders, "others": others, "q": q, "area": area, "designation": designation, "areas": areas,
               "designations": Faculty.DESIGNATIONS, "count": len(rows), "staff": Staff.objects.filter(is_public=True)}
    if request.htmx and request.GET.get("partial"):
        return render(request, "people/partials/directory_results.html", context)
    return render(request, "people/directory.html", context)


def profile(request, slug):
    person = get_object_or_404(Faculty, slug=slug, is_public=True, is_demo=False)
    teaching = person.assignments.current().filter(group__offering__term=Term.current()).select_related("group__offering__course")
    return render(request, "people/profile.html", {"person": person, "teaching": teaching})


# --- students: office staff and the Dean, and coordinators for their own programmes -------------

STUDENT_VIEWERS = ("office_staff", "dean", "programme_coordinator")


def _student_rows(request):
    rows = Student.objects.select_related("programme", "batch", "section")
    shown = rules.visible_programmes(request.user)
    if shown is not None:  # a coordinator sees only the students of their own programmes
        rows = rows.filter(programme_id__in=shown)
    q = request.GET.get("q", "").strip()
    if q:
        found = Q(full_name__icontains=q) | Q(du_enrolment_no__icontains=q) | Q(exam_roll_no__icontains=q)
        if rules.sees_contact_details(request.user):  # a coordinator cannot search by email: that would reveal addresses they may not read
            found |= Q(email__icontains=q)
        rows = rows.filter(found)
    for key in ("programme", "batch", "section", "status"):
        value = request.GET.get(key)
        if value:
            rows = rows.filter(**({f"{key}_id": value} if key != "status" else {"status": value}))
    return rows.order_by("programme__order", "batch__label", "section__label", "full_name")


@portal_view(("office", "faculty"), roles=STUDENT_VIEWERS)
def students(request):
    rows = _student_rows(request)
    if request.GET.get("export") == "xlsx":
        require(rules.can_change_records(request.user), "Only the office downloads the student list.")
        return _export(rows, request)
    shown = rules.visible_programmes(request.user)
    programmes = Programme.objects.filter(is_active=True)
    batches = Batch.objects.filter(status="active").select_related("programme")
    sections = Section.objects.filter(batch__status="active").select_related("batch__programme")
    if shown is not None:
        programmes, batches, sections = programmes.filter(pk__in=shown), batches.filter(programme_id__in=shown), sections.filter(batch__programme_id__in=shown)
    page = Paginator(rows, 50).get_page(request.GET.get("page"))
    context = {"page": page, "q": request.GET.get("q", ""), "programmes": programmes, "batches": batches, "sections": sections,
               "statuses": Student.STATUSES, "filters": request.GET, "total": rows.count(), "can_change": rules.can_change_records(request.user),
               "contact": rules.sees_contact_details(request.user)}
    if request.htmx and request.GET.get("partial"):
        return render(request, "people/partials/student_rows.html", context)
    return render(request, "people/students.html", context)


def _export(rows, request):
    from core.exports import xlsx_response

    audit.log("export", summary=f"Exported {rows.count()} students", actor=request.user)
    header = ["Name", "Email", "Programme", "Batch", "Section", "DU enrolment", "Exam roll", "Status", "Phone"]
    return xlsx_response("students", header, ([s.full_name, s.email, s.programme.short_name, s.batch.label, s.section.label if s.section else "",
                                               s.du_enrolment_no, s.exam_roll_no, s.get_status_display(), s.phone] for s in rows), sheet="Students")


LINKS = [  # other modules' office pages for one student, shown when those modules exist
    ("profiles:review_student", "Profile answers", "id-card"),
    ("services:student_requests", "Requests and documents", "file-text"),
    ("fees:student", "Fees", "wallet"),
    ("attendance:office_student", "Attendance", "clipboard-check"),
]


@portal_view(("office", "faculty"), roles=STUDENT_VIEWERS)
def student_detail(request, pk):
    student = get_object_or_404(Student.objects.select_related("programme", "batch", "section", "user"), pk=pk)
    require(rules.can_see_student(request.user, student), "This student is in another programme.")
    can_change = rules.can_change_records(request.user)
    contact = rules.sees_contact_details(request.user)
    form = StatusForm(request.POST or None, initial={"status": student.status})
    if request.method == "POST":
        require(can_change, "Only the office changes a student's status.")
        if form.is_valid():
            services.change_status(student, form.cleaned_data["status"], form.cleaned_data["reason"], request.user)
            messages.success(request, "Status updated.")
            return redirect("people:student_detail", pk=pk)
    links = []
    for name, label, icon in (LINKS if contact else []):
        try:
            links.append({"url": reverse(name, args=[student.pk]), "label": label, "icon": icon})
        except NoReverseMatch:
            continue
    if can_change and student.is_minor:  # office staff record a parent's or guardian's consent for a student under 18 (modules/privacy)
        try:
            links.append({"url": reverse("privacy:guardian", args=[student.pk]), "label": "Guardian consent", "icon": "shield-check"})
        except NoReverseMatch:
            pass
    if contact and request.method == "GET" and student.user_id != request.user.pk:  # contact details were shown to somebody other than the student
        audit.log_routine("view_restricted", student, summary="Opened a student's contact details", actor=request.user)
    return render(request, "people/student_detail.html", {
        "student": student, "form": form, "links": links, "can_change": can_change, "contact": contact,
        "history": student.status_history.select_related("changed_by") if contact else []})


# --- faculty and staff: office staff change, the Dean reads --------------------------------------

def _changes(form, new=False):
    """The old and new value of each field a form changed, for the audit log."""
    return {"before": None if new else {k: str(form.initial.get(k, "")) for k in form.changed_data},
            "after": {k: str(form.cleaned_data.get(k, "")) for k in form.changed_data}}


@portal_view("office")
def faculty_list(request):
    return render(request, "people/faculty_list.html", {
        "faculty": Faculty.objects.select_related("user").order_by("is_demo", "sort_order", "full_name"),
        "staff": Staff.objects.all(), "can_change": rules.can_change_records(request.user)})


@portal_view("office")
def faculty_edit(request, pk):
    person = get_object_or_404(Faculty, pk=pk)
    can_change = rules.can_change_records(request.user)
    form = FacultyForm(request.POST or None, instance=person)
    if not can_change:
        read_only(form)
    if request.method == "POST":
        if request.POST.get("action") == "invite":
            try:
                user, created = services.link_faculty_account(person, request.user)
            except services.LinkProblem as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, f"Account ready. A sign-in link went to {user.email}." if created else f"{user.email} is now linked to this record.")
            return redirect("people:faculty_edit", pk=pk)
        require(can_change, "Only the office changes faculty records.")
        if form.is_valid():
            changes = _changes(form)
            form.save()
            audit.log("update", person, actor=request.user, changes=changes)
            messages.success(request, f"{person.display_name} saved.")
            return redirect("people:faculty")
    return render(request, "people/faculty_form.html", {"form": form, "person": person, "can_change": can_change,
                                                        "can_invite": request.user.has_role("office_staff", "dean")})


@portal_view("office")
def staff_edit(request, pk=None):
    person = get_object_or_404(Staff, pk=pk) if pk else None
    can_change = rules.can_change_records(request.user)
    form = StaffForm(request.POST or None, instance=person)
    if not can_change:
        read_only(form)
    if request.method == "POST":
        require(can_change, "Only the office changes staff records.")
        if form.is_valid():
            changes = _changes(form, new=person is None)
            saved = form.save()
            audit.log("update" if person else "create", saved, actor=request.user, changes=changes)
            messages.success(request, f"{saved} saved.")
            return redirect("people:faculty")
    return render(request, "people/staff_form.html", {"form": form, "person": person, "can_change": can_change})


@portal_view("faculty")
def my_profile(request):
    person = getattr(request.user, "faculty", None)
    require(person is not None, "Your account is not linked to a faculty record yet.")
    form = MyProfileForm(request.POST or None, request.FILES or None, instance=person)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.log("update", person, summary="Public profile updated")
        messages.success(request, "Profile saved.")
        return redirect("people:my_profile")
    return render(request, "people/my_profile.html", {"form": form, "person": person})
