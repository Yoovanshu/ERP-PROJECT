"""Elective rules: ranking limits, allocation by choice and capacity, publishing into classes, diploma credits."""
import datetime

import pytest
from django.utils import timezone

from modules.academics.models import Course, CourseOffering, GroupMembership
from modules.electives import services
from modules.electives.models import ElectiveOption, ElectiveWindow


@pytest.fixture
def window(structure, student):
    item = ElectiveWindow.objects.create(title="Semester IV electives", term=structure["term"], programme=structure["programme"],
                                         opens_at=timezone.now() - datetime.timedelta(days=1), closes_at=timezone.now() + datetime.timedelta(days=1),
                                         status="open", picks=1, min_choices=1, max_choices=2)
    item.batches.set([structure["batch"]])
    for code in ("MBABAEC10", "MBABAEC11"):
        course = Course.objects.create(code=code, title=code, course_type="programme_elective")
        ElectiveOption.objects.create(window=item, offering=CourseOffering.objects.create(course=course, term=structure["term"]), capacity=1)
    return item


def _students(structure, make_user, n):
    from modules.people.models import Student

    return [Student.objects.create(user=make_user(f"s{i}@test.example", "student"), student_type_id="MBA", programme=structure["programme"],
                                   batch=structure["batch"], section=structure["section"], full_name=f"Student {i}", status="active") for i in range(n)]


def test_ranking_limits_and_closed_window(window, student):
    first, second = [str(o.pk) for o in window.options.all()]
    with pytest.raises(services.ElectiveProblem):
        services.save_preferences(window, student, [], student.user)
    pref = services.save_preferences(window, student, [second, first, second], student.user)
    assert pref.rankings == [second, first]  # duplicates dropped, order kept
    ElectiveWindow.objects.filter(pk=window.pk).update(closes_at=timezone.now() - datetime.timedelta(minutes=1))
    window.refresh_from_db()
    with pytest.raises(services.ElectiveProblem):
        services.save_preferences(window, student, [first], student.user)


def test_allocation_respects_choice_capacity_and_submission_order(window, student, structure, make_user):
    early, late = student, _students(structure, make_user, 1)[0]
    first, second = [str(o.pk) for o in window.options.all()]
    services.save_preferences(window, early, [first, second])
    services.save_preferences(window, late, [first, second])
    with pytest.raises(services.ElectiveProblem):
        services.allocate(window)  # still open
    ElectiveWindow.objects.filter(pk=window.pk).update(status="closed", closes_at=timezone.now())
    window.refresh_from_db()
    result = services.allocate(window)
    assert result == {"placed": 2, "first_choice": 1, "unranked": 0}
    got = {a.student_id: (str(a.option_id), a.rank_given) for a in window.allocations.all()}
    assert got[early.pk] == (first, 1) and got[late.pk] == (second, 2)


def test_publish_puts_students_in_one_group_per_option(window, student, structure, make_user):
    others = _students(structure, make_user, 1)
    ElectiveOption.objects.update(capacity=5)
    for s in [student] + others:
        services.save_preferences(window, s, [str(window.options.first().pk)])
    ElectiveWindow.objects.filter(pk=window.pk).update(status="closed", closes_at=timezone.now())
    window.refresh_from_db()
    services.allocate(window)
    assert services.publish(window) == 2
    option = window.options.first()
    option.refresh_from_db()
    assert option.group_id and GroupMembership.objects.filter(group=option.group).count() == 2


def test_diploma_credits_count_one_specialisation(structure, student):
    from modules.academics.models import Enrollment, Specialisation

    finance = Specialisation.objects.create(name="Finance")
    for code in ("DSEF01", "DSEF02"):
        course = Course.objects.create(code=code, title=code, course_type="dse", specialisation=finance, credits=4)
        Enrollment.objects.create(student=student, offering=CourseOffering.objects.create(course=course, term=structure["term"]), source="elective")
    assert services.diploma_progress(student)["qualifies"] == "Finance"
