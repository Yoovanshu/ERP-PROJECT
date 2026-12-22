"""Read-only academic queries used by pages and other modules."""
from django.db.models import Count, Q

from .models import GroupMembership, Programme, ProgrammeCourse, TeachingGroup, Term, current_assignment_q, current_assignments_prefetch


def groups_for_student(student, term=None):
    """Teaching groups a student sits in: through their section or an explicit membership."""
    term = term or Term.current()
    query = Q(memberships__student=student)
    if student.section_id:
        query |= Q(sections=student.section_id)
    return (TeachingGroup.objects.filter(query, offering__term=term).distinct()
            .select_related("offering__course", "offering__programme").prefetch_related(current_assignments_prefetch()))


def students_in_groups(groups):
    """{group id: set of student ids} for many teaching groups at once, in three queries however many groups there are.

    The same answer as `TeachingGroup.student_ids()` (explicit members, plus the active students of the group's sections), for a list page that
    would otherwise ask the database three times for every group."""
    from modules.people.models import Student

    found = {group.pk: set() for group in groups}
    for group_id, student_id in GroupMembership.objects.filter(group_id__in=found).values_list("group_id", "student_id"):
        found[group_id].add(student_id)
    groups_of_section = {}
    for group_id, section_id in TeachingGroup.sections.through.objects.filter(teachinggroup_id__in=found).values_list("teachinggroup_id", "section_id"):
        groups_of_section.setdefault(section_id, []).append(group_id)
    if groups_of_section:
        for student_id, section_id in Student.objects.filter(section_id__in=groups_of_section, status="active").values_list("id", "section_id"):
            for group_id in groups_of_section[section_id]:
                found[group_id].add(student_id)
    return found


def groups_for_faculty(faculty, term=None):
    """The teaching groups this person teaches now in a term (the current one by default). Not the groups they were taken off."""
    term = term or Term.current()
    return (TeachingGroup.objects.filter(current_assignment_q("assignments__"), assignments__faculty=faculty, offering__term=term).distinct()
            .select_related("offering__course", "offering__programme").prefetch_related("sections__batch__programme"))


def programme_structure(programme):
    """{"semesters": [(n, [rows])], "baskets": [(name, [rows])]} for the programme page."""
    rows = ProgrammeCourse.objects.filter(programme=programme).select_related("course", "course__specialisation").order_by("term_number", "order", "course__code")
    semesters, baskets = {}, {}
    for row in rows:
        if row.is_mandatory and row.term_number:
            semesters.setdefault(row.term_number, []).append(row)
        else:
            key = row.basket or row.course.get_course_type_display()
            baskets.setdefault(key, [])
            if row.course_id not in {r.course_id for r in baskets[key]}:
                baskets[key].append(row)
    return {"semesters": sorted(semesters.items()), "baskets": list(baskets.items())}


def coordinators(programme):
    from modules.people.models import Faculty

    names = [programme.short_name, programme.name]
    if programme.code == "phd":
        names.append("PhD programme")
    query = Q()
    for name in names:
        query |= Q(role_note__icontains=name)
    return list(Faculty.objects.filter(query, is_public=True, is_demo=False).exclude(user__is_active=False).order_by("sort_order"))


def structure_overview():
    return (Programme.objects.filter(is_active=True)
            .prefetch_related("batches__sections")
            .annotate(student_count=Count("students", filter=Q(students__status="active"))))
