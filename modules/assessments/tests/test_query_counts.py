"""The marks lists and the student's marks cost the same number of queries for 2 courses or 12 (found by scripts/dev/query_report.py: the office
course list asked the database about every course in turn, 700 queries for a term)."""
from decimal import Decimal

import pytest

from core.tests.queries import same_for_any_size
from modules.academics.models import Course, CourseOffering, TeachingGroup
from modules.academics.selectors import groups_for_student
from modules.assessments import selectors, services
from modules.assessments.models import AssessmentComponent, Mark, MarkLock
from modules.assessments.module import AssessmentsModule


@pytest.fixture
def more_courses(structure, student, faculty):
    """`more_courses(n)` adds n courses to the term, each with a group of the student's section, two components and one mark."""
    def add(count):
        for _ in range(count):
            number = CourseOffering.objects.count() + 1
            course = Course.objects.create(code=f"MORE{number:03d}", title=f"More course {number}")
            offering = CourseOffering.objects.create(course=course, term=structure["term"], programme=structure["programme"])
            group = TeachingGroup.objects.create(offering=offering, label=f"Group {number}")
            group.sections.add(structure["section"])
            first = AssessmentComponent.objects.create(offering=offering, name="Test", max_marks=Decimal(20), weight=Decimal(50), order=1)
            AssessmentComponent.objects.create(offering=offering, name="Project", max_marks=Decimal(40), weight=Decimal(50), order=2)
            Mark.objects.create(component=first, student=student, marks=Decimal(15))

    return add


def test_the_course_lists_make_the_same_queries_for_few_and_many_courses(structure, more_courses):
    def measure():
        return selectors.statuses(CourseOffering.objects.filter(term=structure["term"]).select_related("course", "programme"))

    few, many = same_for_any_size(more_courses, measure, small=2, large=12)
    assert few == many and many <= 8  # the courses themselves, then seven queries for all of them
    assert len(measure()) == 15  # the course the fixtures made plus fourteen


def test_the_bulk_status_says_what_the_one_course_status_says(structure, more_courses, faculty, student):
    more_courses(3)
    offering = structure["offering"]
    services.save_component(offering, faculty.user, "Class test", 20, 100)
    component = offering.components.get()
    services.save_grid(offering, faculty.user, {(str(student.pk), str(component.pk)): "18"})
    services.release(component, faculty.user)
    offerings = list(CourseOffering.objects.filter(term=structure["term"]).select_related("course", "programme"))
    by_offering = {row["offering"].pk: row for row in selectors.statuses(offerings)}
    row = by_offering[offering.pk]
    assert (row["components"], row["weights"], row["entered"], row["expected"], row["released"], row["locked"]) == (1, Decimal("100.0"), 1, 1, 1, False)
    assert selectors.status(offering) == row
    other = next(o for o in offerings if o.pk != offering.pk)
    assert by_offering[other.pk]["components"] == 2 and by_offering[other.pk]["entered"] == 1 and by_offering[other.pk]["expected"] == 2
    MarkLock.objects.create(offering=other, locked_by=faculty.user)
    assert {r["offering"].pk: r for r in selectors.statuses(offerings)}[other.pk]["locked"] is True


def test_a_course_with_no_groups_or_components_is_listed_with_zeroes(structure):
    course = Course.objects.create(code="EMPTY001", title="Empty")
    offering = CourseOffering.objects.create(course=course, term=structure["term"], programme=structure["programme"])
    row = selectors.statuses([offering])[0]
    assert (row["components"], row["entered"], row["expected"], row["released"], row["locked"], row["lock"]) == (0, 0, 0, 0, False, None)


def test_the_students_marks_for_every_course_cost_the_same_queries_whatever_the_number_of_courses(structure, student, more_courses):
    few, many = same_for_any_size(more_courses, lambda: selectors.student_views(student, groups_for_student(student)), small=2, large=12)
    assert few == many and many <= 9


def test_the_bulk_marks_view_equals_the_single_course_view_released_and_locked(structure, more_courses, student, faculty, make_user):
    more_courses(2)
    offering = structure["offering"]
    test = services.save_component(offering, faculty.user, "Class test", 20, 100)
    services.save_grid(offering, faculty.user, {(str(student.pk), str(test.pk)): "18"})
    for stage in ("nothing released", "released", "locked"):
        if stage == "released":
            services.release(test, faculty.user)
        if stage == "locked":
            coordinator = make_user("c@test.example", "faculty", "programme_coordinator", scope={"programme_coordinator": ("programme", structure["programme"].pk)})
            for item in CourseOffering.objects.filter(term=structure["term"]):
                services.lock(item, coordinator)
        bulk = selectors.student_views(student, groups_for_student(student))
        for item in CourseOffering.objects.filter(term=structure["term"]):
            single = selectors.student_view(student, item)
            mine = bulk[item.pk]
            assert (mine["locked"], mine["pending"], mine["total"]) == (single["locked"], single["pending"], single["total"]), (stage, item.course.code)
            assert [(c.pk, m.pk if m else None) for c, m in mine["rows"]] == [(c.pk, m.pk if m else None) for c, m in single["rows"]], (stage, item.course.code)


def test_the_subject_facts_for_all_subjects_equal_those_asked_one_at_a_time(structure, student, more_courses, faculty):
    more_courses(3)
    offering = structure["offering"]
    test = services.save_component(offering, faculty.user, "Class test", 20, 100)
    services.save_grid(offering, faculty.user, {(str(student.pk), str(test.pk)): "18"})
    services.release(test, faculty.user)
    module = AssessmentsModule()
    groups = list(groups_for_student(student))
    bulk = module.subject_facts_for(student, groups)
    assert bulk == {group.pk: module.subject_facts(student, group) for group in groups}
    assert bulk[structure["group"].pk][0]["value"] == "Class test: 18 / 20"
