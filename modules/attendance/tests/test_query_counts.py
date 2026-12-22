"""Attendance reads cost the same number of queries for 3 students or 300, and for 2 subjects or 12 (found by scripts/dev/query_report.py)."""
import datetime

import pytest
from django.utils import timezone

from core.tests.queries import same_for_any_size
from modules.academics.models import Course, CourseOffering, TeachingGroup
from modules.academics.selectors import groups_for_student
from modules.attendance import services
from modules.attendance.models import AttendanceRecord
from modules.attendance.module import AttendanceModule
from modules.people.models import Student
from modules.timetable.models import ClassSession


@pytest.fixture
def class_sessions(structure, aware):
    """Five finished classes of the group, which is all a student needs to count (a shortage needs at least four)."""
    return [ClassSession.objects.create(group=structure["group"], date=timezone.localdate() - datetime.timedelta(days=n + 1),
                                        starts_at=aware(-n - 1, "10:00"), ends_at=aware(-n - 1, "11:00")) for n in range(5)]


@pytest.fixture
def more_students(structure, make_user, class_sessions):
    """`more_students(n)` adds n students to the section who missed every class, so each is below the minimum in the group."""
    made = []

    def add(count):
        for _ in range(count):
            number = len(made) + 1
            user = make_user(f"short{number}@test.example", "student")
            student = Student.objects.create(user=user, student_type_id="MBA", programme=structure["programme"], batch=structure["batch"],
                                             section=structure["section"], full_name=f"Short Student {number}", status="active", classifier_confirmed=True)
            made.append(student)
            AttendanceRecord.objects.bulk_create([AttendanceRecord(session=s, student=student, status="absent") for s in class_sessions])

    return add


def test_the_shortage_list_makes_the_same_queries_for_few_and_many_students(structure, more_students):
    few, many = same_for_any_size(more_students, lambda: services.shortages(structure["term"]), small=2, large=12)
    assert few == many and many <= 5
    assert len(services.shortages(structure["term"])) == 14  # and it lists every one of them


def test_the_programmes_own_minimum_beats_the_default_and_the_default_beats_the_settings(structure, student, class_sessions, settings):
    from modules.attendance.models import AttendancePolicy

    AttendanceRecord.objects.bulk_create([AttendanceRecord(session=s, student=student, status="present" if n < 4 else "absent")
                                          for n, s in enumerate(class_sessions)])  # 4 of 5: 80%
    settings.FCB = {**settings.FCB, "ATTENDANCE_MIN_PERCENT": 85}
    assert len(services.shortages(structure["term"])) == 1  # no policy row at all: the setting's 85% applies
    AttendancePolicy.objects.create(min_percent=75, edit_window_hours=72)
    assert services.shortages(structure["term"]) == []  # the default row's 75% beats the setting
    own = AttendancePolicy.objects.create(programme=structure["programme"], min_percent=90, edit_window_hours=72)
    assert len(services.shortages(structure["term"])) == 1  # the programme's own 90% beats the default
    own.min_percent = 50
    own.save()
    assert services.shortages(structure["term"]) == []


def test_the_subjects_page_facts_cost_the_same_for_two_subjects_and_twelve(structure, student, class_sessions):
    AttendanceRecord.objects.bulk_create([AttendanceRecord(session=s, student=student, status="present") for s in class_sessions])

    def more_subjects(count):
        for _ in range(count):
            number = TeachingGroup.objects.count() + 1
            course = Course.objects.create(code=f"EXTRA{number}", title=f"Extra course {number}")
            offering = CourseOffering.objects.create(course=course, term=structure["term"], programme=structure["programme"])
            group = TeachingGroup.objects.create(offering=offering, label=f"Group {number}")
            group.sections.add(structure["section"])
            ClassSession.objects.create(group=group, date=timezone.localdate(), starts_at=timezone.now() - datetime.timedelta(hours=3),
                                        ends_at=timezone.now() - datetime.timedelta(hours=2))
            AttendanceRecord.objects.create(session=ClassSession.objects.filter(group=group).first(), student=student, status="absent")

    module = AttendanceModule()
    few, many = same_for_any_size(more_subjects, lambda: module.subject_facts_for(student, list(groups_for_student(student))), small=1, large=11)
    assert few == many and many <= 9  # the groups lookup is in this number too; what matters is that it does not grow


def test_the_bulk_facts_say_exactly_what_the_one_subject_facts_say(structure, student, class_sessions):
    AttendanceRecord.objects.bulk_create([AttendanceRecord(session=s, student=student, status="present" if n < 3 else "absent")
                                          for n, s in enumerate(class_sessions)])
    module = AttendanceModule()
    groups = list(groups_for_student(student))
    bulk = module.subject_facts_for(student, groups)
    assert bulk == {group.pk: module.subject_facts(student, group) for group in groups}
    assert bulk[structure["group"].pk][0]["label"] == "Attendance" and bulk[structure["group"].pk][0]["value"].startswith("60%")
    other = TeachingGroup.objects.create(offering=structure["offering"], label="No classes yet")
    assert module.subject_facts_for(student, [other]) == {other.pk: []}  # nothing marked: nothing to say
