"""Student records: office staff change them, the Dean reads them, a coordinator reads their own programme, a teacher sees only their classes."""
import pytest
from django.urls import reverse

from core.models import AuditEvent, User
from modules.people import rules, services
from modules.people.models import Faculty, Staff, Student


def import_row(email, name="Imported Student", programme="mba-ba", batch="2025-27"):
    return {"name": name, "email": email, "programme": programme, "batch": batch, "section": "", "enrolment_no": "E1", "exam_roll_no": "R1", "phone": ""}


# --- the list and the record ---------------------------------------------------------------------------------

def test_office_staff_and_the_dean_see_every_student(client, cast):
    for person in (cast.office, cast.dean):
        client.force_login(person)
        html = client.get(reverse("people:students")).content.decode()
        assert "Asha Rao" in html and "Ravi Nair" in html


def test_a_coordinator_sees_only_the_students_of_their_own_programme(client, cast):
    client.force_login(cast.coordinator)
    html = client.get(reverse("people:students")).content.decode()
    assert "Asha Rao" in html and "Ravi Nair" not in html
    client.force_login(cast.other_coordinator)
    html = client.get(reverse("people:students")).content.decode()
    assert "Ravi Nair" in html and "Asha Rao" not in html


@pytest.mark.parametrize("who", ["admin", "outsider", "instructor", "tutor", "ended_coordinator"])
def test_teachers_students_and_the_super_admin_are_refused_the_student_list(client, cast, who):
    person = getattr(cast, who)
    client.force_login(getattr(person, "user", person))
    assert client.get(reverse("people:students")).status_code == 403
    assert client.get(reverse("people:student_detail", args=[cast.student.pk])).status_code == 403


def test_a_coordinator_opens_a_student_of_their_programme_with_a_shorter_record(client, cast):
    client.force_login(cast.coordinator)
    html = client.get(reverse("people:student_detail", args=[cast.student.pk])).content.decode()
    assert "Asha Rao" in html and cast.student.email not in html and "Change status" not in html and "Profile answers" not in html
    assert client.get(reverse("people:student_detail", args=[cast.student2.pk])).status_code == 403  # another programme


def test_the_dean_and_office_staff_see_the_full_record_but_only_office_staff_change_the_status(client, cast):
    url = reverse("people:student_detail", args=[cast.student.pk])
    client.force_login(cast.dean)
    html = client.get(url).content.decode()
    assert cast.student.email in html and "Change status" not in html
    client.force_login(cast.office)
    assert "Change status" in client.get(url).content.decode()


@pytest.mark.parametrize("who", ["dean", "coordinator", "other_coordinator", "admin", "outsider", "instructor"])
def test_a_refused_status_change_changes_nothing(client, cast, who):
    person = getattr(cast, who)
    client.force_login(getattr(person, "user", person))
    assert client.post(reverse("people:student_detail", args=[cast.student.pk]), {"status": "withdrawn", "reason": "Test"}).status_code == 403
    cast.student.refresh_from_db()
    assert cast.student.status == "active"


def test_office_staff_change_a_status_and_the_audit_log_has_before_and_after(client, cast):
    client.force_login(cast.office)
    assert client.post(reverse("people:student_detail", args=[cast.student.pk]), {"status": "on_leave", "reason": "Medical"}).status_code == 302
    cast.student.refresh_from_db()
    assert cast.student.status == "on_leave"
    event = AuditEvent.objects.filter(object_type="people.Student", object_id=str(cast.student.pk)).latest("at")
    assert event.changes == {"before": {"status": "active"}, "after": {"status": "on_leave", "reason_given": True}}


def test_the_service_refuses_anyone_but_office_staff(cast):
    from django.core.exceptions import PermissionDenied

    for person in (cast.dean, cast.coordinator, cast.admin, cast.instructor.user):
        with pytest.raises(PermissionDenied):
            services.change_status(cast.student, "withdrawn", "No", person)
        with pytest.raises(PermissionDenied):
            services.commit_rows([], False, person)
    assert services.change_status(cast.student, "withdrawn", "Yes", cast.office).status == "withdrawn"


def test_the_export_and_the_import_are_for_office_staff_only(client, cast):
    client.force_login(cast.office)
    assert client.get(reverse("people:students") + "?export=xlsx").status_code == 200
    assert client.get(reverse("people:import")).status_code == 200
    for person in (cast.dean, cast.coordinator):
        client.force_login(person)
        assert client.get(reverse("people:students") + "?export=xlsx").status_code == 403
        assert client.get(reverse("people:import")).status_code == 403


def test_a_coordinator_cannot_search_by_email(client, cast):
    client.force_login(cast.coordinator)
    assert "Asha Rao" not in client.get(reverse("people:students"), {"q": "student@test.example"}).content.decode().split("<tbody>")[-1]
    assert "Asha Rao" in client.get(reverse("people:students"), {"q": "Asha"}).content.decode()
    client.force_login(cast.office)
    assert "Asha Rao" in client.get(reverse("people:students"), {"q": "student@test.example"}).content.decode()


def test_the_quick_find_follows_the_same_scope(rf, cast):
    from modules.people.module import PeopleModule

    request = rf.get("/portal/find/")
    found = {}
    for name, person in (("office", cast.office), ("dean", cast.dean), ("coordinator", cast.coordinator), ("teacher", cast.instructor.user), ("student", cast.student.user), ("admin", cast.admin)):
        request.user = person
        found[name] = {hit.title for hit in PeopleModule().portal_search("a", request) if hit.kind == "Student"}
    assert {"Asha Rao", "Ravi Nair"} <= found["office"] and {"Asha Rao", "Ravi Nair"} <= found["dean"]
    assert found["coordinator"] == {"Asha Rao"}
    assert not found["teacher"] and not found["student"] and not found["admin"]


def test_the_rules_say_the_same_thing(cast):
    assert rules.can_change_records(cast.office) and not rules.can_change_records(cast.dean)
    assert rules.can_see_student(cast.coordinator, cast.student) and not rules.can_see_student(cast.coordinator, cast.student2)
    assert rules.can_see_student(cast.dean, cast.student2) and not rules.can_see_student(cast.admin, cast.student)


# --- a teacher sees students only in the classes they teach ----------------------------------------------

def test_a_teacher_sees_the_class_list_of_their_own_groups_only(client, cast):
    url = reverse("academics:my_teaching")
    client.force_login(cast.other_teacher.user)
    own = client.get(url, {"roster": str(cast.group2.pk)}, HTTP_HX_REQUEST="true").content.decode()
    other = client.get(url, {"roster": str(cast.group.pk)}, HTTP_HX_REQUEST="true").content.decode()
    assert "Ravi Nair" in own and "Asha Rao" not in own
    assert "Asha Rao" not in other  # a group of the same course that they do not teach


def test_the_class_list_shows_name_roll_number_and_class_and_nothing_private(client, cast):
    cast.student.phone, cast.student.exam_roll_no = "9876543210", "ROLL-77"
    cast.student.save()
    client.force_login(cast.instructor.user)
    html = client.get(reverse("academics:my_teaching"), {"roster": str(cast.group.pk)}, HTTP_HX_REQUEST="true").content.decode()
    assert "Asha Rao" in html and "ROLL-77" in html
    assert "9876543210" not in html and cast.student.email not in html


# --- the import cannot hand a student record to a staff account ------------------------------------------

def test_the_import_refuses_an_email_that_belongs_to_a_teacher_or_a_staff_account(cast, make_user):
    teacher_row, staff_row, dean_row, fresh_row = (import_row(cast.instructor.user.email), import_row("clerk-staff@test.example"),
                                                    import_row(cast.dean.email), import_row("fresh@students.example"))
    Staff.objects.create(full_name="Clerk", designation="Clerk", user=make_user("clerk-staff@test.example", "student"))
    checked = services.check_rows([teacher_row, staff_row, dean_row, fresh_row])
    assert [bool(r["errors"]) for r in checked] == [True, True, True, False]
    assert "faculty or staff" in checked[0]["errors"][0] and "staff role" in checked[2]["errors"][0]


def test_the_import_never_commits_a_row_that_became_a_staff_account_after_the_check(cast):
    checked = services.check_rows([import_row("late@students.example", name="Late Student")])
    assert not checked[0]["errors"]
    Faculty.objects.create(full_name="Late Teacher", designation="guest", email="late@students.example", is_public=False,
                           user=User.objects.create_user(email="late@students.example", first_name="Late"))
    assert services.commit_rows(checked, False, cast.office) == (0, 0)
    assert not Student.objects.filter(email="late@students.example").exists()


def test_a_normal_import_still_works_and_gives_the_student_role(cast):
    checked = services.check_rows([import_row("new.student@students.example", name="New Student")])
    assert services.commit_rows(checked, False, cast.office) == (1, 0)
    student = Student.objects.get(email="new.student@students.example")
    assert student.user.has_role("student") and student.programme.code == "mba-ba"
