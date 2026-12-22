"""The people the teaching modules' permission tests need, built once the same way everywhere.

Each module's `tests/conftest.py` offers a `cast` fixture that calls `make_cast`. The cast is one course (the `structure` offering) with
two teaching groups, who teaches each, the people who must be refused, and the programme coordinators:

    cast.group, cast.group2           two groups of the same offering
    cast.instructor                   the `faculty` fixture: instructor of group (a Faculty record with an account)
    cast.tutor                        a tutor of group
    cast.other_teacher                the instructor of group2 only
    cast.student, cast.student2       a student in group, a student in group2
    cast.coordinator                  coordinator of the offering's programme (MBA (BA)), with no teaching
    cast.other_coordinator            coordinator of another programme (M.Com)
    cast.ended_coordinator            was coordinator of MBA (BA) until yesterday
    cast.teaching_coordinator         instructor of group2 and coordinator of its programme at the same time
    cast.office, cast.dean, cast.admin, cast.outsider (a student account with no student record)
"""
import datetime
from types import SimpleNamespace

from django.utils import timezone


def make_cast(make_user, structure, faculty, student):
    from core.models import RoleAssignment
    from modules.academics.models import TeachingAssignment, TeachingGroup
    from modules.people.models import Faculty, Student

    programme, mcom = structure["programme"], structure["mcom"]
    scope_mba = {"programme_coordinator": ("programme", programme.pk)}
    group2 = TeachingGroup.objects.create(offering=structure["offering"], label="MBA (BA) second group")
    group2.sections.add(structure["mcom_section"])
    student2 = Student.objects.create(user=make_user("student2@test.example", "student", first_name="Ravi"), student_type_id="MCOM", programme=mcom,
                                      batch=structure["mcom_batch"], section=structure["mcom_section"], full_name="Ravi Nair", status="active",
                                      email="student2@test.example", classifier_confirmed=True)

    def teacher(email, name, group, role):
        person = Faculty.objects.create(user=make_user(email, "faculty", first_name=name), title="Dr.", full_name=f"{name} Test",
                                        designation="assistant_professor", is_public=False)
        TeachingAssignment.objects.create(group=group, faculty=person, role=role)
        return person

    tutor = teacher("tutor@test.example", "Tara", structure["group"], "tutor")
    other_teacher = teacher("other-teacher@test.example", "Omar", group2, "instructor")
    teaching_coordinator = teacher("teach-coord@test.example", "Tina", group2, "co_instructor")
    teaching_coordinator.user.role_assignments.create(role_id="programme_coordinator", scope_type="programme", scope_id=str(programme.pk))
    ended = make_user("ended-coordinator@test.example", "faculty", first_name="Esha")
    RoleAssignment.objects.create(user=ended, role_id="programme_coordinator", scope_type="programme", scope_id=str(programme.pk),
                                  valid_until=timezone.localdate() - datetime.timedelta(days=1))
    return SimpleNamespace(
        structure=structure, group=structure["group"], group2=group2, instructor=faculty, tutor=tutor, other_teacher=other_teacher,
        student=student, student2=student2, teaching_coordinator=teaching_coordinator, ended_coordinator=ended,
        coordinator=make_user("coordinator@test.example", "faculty", "programme_coordinator", first_name="Chitra", scope=scope_mba),
        other_coordinator=make_user("other-coordinator@test.example", "faculty", "programme_coordinator", first_name="Omkar",
                                    scope={"programme_coordinator": ("programme", mcom.pk)}),
        office=make_user("clerk@test.example", "office_staff", first_name="Neha"), dean=make_user("dean@test.example", "dean", first_name="Dara"),
        admin=make_user("admin@test.example", "super_admin", first_name="Ada"), outsider=make_user("outsider@test.example", "student", first_name="Oli"))
