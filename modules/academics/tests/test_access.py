"""The shared answers to "who teaches this?" and "who coordinates this?" that marks, attendance, timetable and electives rely on."""
import datetime

from django.utils import timezone

from modules.academics import access
from modules.academics.models import Course, CourseOffering, TeachingGroup


def test_teaching_roles_are_told_apart(structure, cast):
    group = structure["group"]
    assert access.teaches_group(cast.instructor.user, group) and access.instructs_group(cast.instructor.user, group)
    assert access.teaches_group(cast.tutor.user, group) and not access.instructs_group(cast.tutor.user, group)  # a tutor teaches but does not instruct
    assert not access.teaches_group(cast.other_teacher.user, group) and not access.instructs_group(cast.other_teacher.user, group)
    assert access.instructs_group(cast.teaching_coordinator.user, cast.group2)  # a co-instructor counts as an instructor


def test_the_offering_level_checks_look_at_every_group(structure, cast):
    offering = structure["offering"]
    assert access.teaches_offering(cast.other_teacher.user, offering) and access.instructs_offering(cast.other_teacher.user, offering)
    assert access.teaches_offering(cast.tutor.user, offering) and not access.instructs_offering(cast.tutor.user, offering)
    assert [g.pk for g in access.groups_taught(cast.tutor.user, offering)] == [structure["group"].pk]
    assert [g.pk for g in access.groups_instructed(cast.other_teacher.user, offering)] == [cast.group2.pk]
    assert not list(access.groups_instructed(cast.tutor.user, offering))


def test_anonymous_and_unrelated_people_teach_nothing(structure, cast):
    from django.contrib.auth.models import AnonymousUser

    assert not access.teaches_group(AnonymousUser(), structure["group"]) and not access.teaches_offering(AnonymousUser(), structure["offering"])
    assert not access.teaches_group(cast.office, structure["group"]) and not access.teaches_group(cast.coordinator, structure["group"])
    assert list(access.groups_taught(AnonymousUser(), structure["offering"])) == []


def test_a_coordinator_coordinates_the_groups_of_their_programme_only(structure, cast):
    assert access.coordinates_group(cast.coordinator, structure["group"]) and access.coordinates_offering(cast.coordinator, structure["offering"])
    assert not access.coordinates_group(cast.other_coordinator, structure["group"])
    assert not access.coordinates_group(cast.ended_coordinator, structure["group"])  # the role ended yesterday
    assert not access.coordinates_group(cast.office, structure["group"])
    assert access.coordinator_programmes(cast.coordinator) == {str(structure["programme"].pk)}


def test_a_shared_elective_belongs_to_the_programmes_of_its_students_and_sections(structure, cast, student, make_user):
    from modules.people.models import Student

    shared = CourseOffering.objects.create(course=Course.objects.create(code="SHARED1", title="Shared"), term=structure["term"], programme=None)
    group = TeachingGroup.objects.create(offering=shared, label="Open elective")
    assert access.programme_ids_of_group(group) == set()
    group.sections.add(structure["section"])
    assert access.programme_ids_of_group(group) == {str(structure["programme"].pk)}
    mcom_student = Student.objects.create(user=make_user("mc@test.example", "student"), student_type_id="MCOM", programme=structure["mcom"], batch=structure["mcom_batch"],
                                          full_name="Mia Cohen", status="active")
    group.memberships.create(student=mcom_student)
    assert access.programme_ids_of_group(group) == {str(structure["programme"].pk), str(structure["mcom"].pk)}
    assert access.programme_ids_of_offering(shared) == access.programme_ids_of_group(group)
    assert access.coordinates_group(cast.coordinator, group) and access.coordinates_group(cast.other_coordinator, group)


def test_only_the_office_staff_role_makes_office_staff(cast):
    assert access.is_office_staff(cast.office)
    assert not access.is_office_staff(cast.dean) and not access.is_office_staff(cast.admin) and not access.is_office_staff(cast.coordinator)


def test_a_role_that_has_not_started_gives_nothing(structure, make_user):
    from core.models import RoleAssignment

    person = make_user("future@test.example", "faculty")
    RoleAssignment.objects.create(user=person, role_id="programme_coordinator", scope_type="programme", scope_id=str(structure["programme"].pk),
                                  valid_from=timezone.localdate() + datetime.timedelta(days=3))
    assert access.coordinator_programmes(person) == set()
    assert not access.coordinates_offering(person, structure["offering"])
