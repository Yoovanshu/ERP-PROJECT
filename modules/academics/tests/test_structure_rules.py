"""Academic structure: office staff change it, the Dean reads it, teacher assignment is audited and told."""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent, Notification
from modules.academics import services
from modules.academics.models import AcademicYear, Batch, CalendarEvent, TeachingAssignment, Term


@pytest.fixture
def next_term(structure):
    year = AcademicYear.objects.create(label="2027-28", starts_on=structure["year"].ends_on + datetime.timedelta(days=1), ends_on=structure["year"].ends_on + datetime.timedelta(days=365))
    return Term.objects.create(academic_year=year, kind="even", label="Semester II and IV", starts_on=year.starts_on, ends_on=year.starts_on + datetime.timedelta(days=120))


def events(obj):
    return list(AuditEvent.objects.filter(object_type=obj._meta.label, object_id=str(obj.pk)).order_by("at"))


# --- writes are for office staff ----------------------------------------------------------------------

def test_office_staff_switch_the_current_term_and_it_is_audited(structure, cast, next_term):
    services.set_current_term(next_term, cast.office)
    assert Term.current() == next_term
    event = events(next_term)[-1]
    assert event.changes["before"]["current_term"] == str(structure["term"]) and event.changes["after"]["current_term"] == str(next_term)


@pytest.mark.parametrize("who", ["dean", "coordinator", "admin", "outsider", "instructor", "ended_coordinator"])
def test_nobody_but_office_staff_changes_the_structure(structure, cast, next_term, who):
    person = getattr(cast, who)
    person = getattr(person, "user", person)
    for call in (lambda: services.set_current_term(next_term, person), lambda: services.create_offerings_from_structure(structure["term"], person),
                 lambda: services.promote_batches(person), lambda: services.assign_teacher(structure["group"], cast.other_teacher, person),
                 lambda: services.remove_teacher(structure["group"], person)):
        with pytest.raises(PermissionDenied):
            call()
    assert Term.current() == structure["term"]
    assert TeachingAssignment.objects.current().get(group=structure["group"], role="instructor").faculty == cast.instructor


def test_promotion_graduates_the_students_of_finished_batches_and_records_before_and_after(structure, cast):
    old = Batch.objects.create(programme=structure["programme"], label="2023-25", intake_year=2023, expected_end_year=2025)
    moved = services.promote_batches(cast.office, today=datetime.date(2026, 10, 1))
    assert old in moved and Batch.objects.get(pk=old.pk).status == "alumni"
    event = events(old)[-1]
    assert event.changes["before"]["batch_status"] == "active" and event.changes["after"]["batch_status"] == "alumni"


# --- teachers on groups -----------------------------------------------------------------------------------

def test_assigning_a_teacher_records_before_and_after(structure, cast):
    services.assign_teacher(structure["group"], cast.other_teacher, cast.office)
    assert TeachingAssignment.objects.current().get(group=structure["group"], role="instructor").faculty == cast.other_teacher
    event = events(structure["group"])[-1]
    assert event.actor == cast.office
    assert event.changes["before"]["instructor"] == cast.instructor.display_name and event.changes["after"] == {"instructor": cast.other_teacher.display_name}


def test_the_new_teacher_the_old_teacher_and_the_programme_coordinators_are_told(structure, cast):
    services.assign_teacher(structure["group"], cast.other_teacher, cast.office)
    assert Notification.objects.filter(user=cast.other_teacher.user, title__startswith="You now teach").exists()
    assert Notification.objects.filter(user=cast.instructor.user, title__startswith="You no longer teach").exists()
    told = Notification.objects.filter(user=cast.coordinator, title__startswith="Teacher changed").get()
    assert cast.other_teacher.display_name in told.body and cast.instructor.display_name in told.body
    assert not Notification.objects.filter(user=cast.other_coordinator).exists()  # another programme's coordinator
    assert not Notification.objects.filter(user=cast.ended_coordinator).exists()  # a role that has ended is not told
    assert not Notification.objects.filter(user=cast.office).exists()  # nor the person who made the change


def test_assigning_the_same_teacher_again_changes_nothing(structure, cast):
    before = AuditEvent.objects.count()
    services.assign_teacher(structure["group"], cast.instructor, cast.office)
    assert AuditEvent.objects.count() == before and not Notification.objects.exists()


def test_a_tutor_who_becomes_the_instructor_keeps_one_row_and_the_old_instructor_row_is_ended(structure, cast):
    services.assign_teacher(structure["group"], cast.tutor, cast.office)
    rows = {a.faculty_id: a.role for a in TeachingAssignment.objects.current().filter(group=structure["group"])}
    assert rows == {cast.tutor.pk: "instructor"}
    old = TeachingAssignment.objects.get(group=structure["group"], faculty=cast.instructor)
    assert old.ended_on == timezone.localdate()  # the old instructor row stays as history
    assert events(structure["group"])[-1].changes["before"]["new_teacher_had_role"] == "tutor"


def test_removing_a_teacher_ends_the_assignment_and_is_audited_and_told(structure, cast):
    assert services.remove_teacher(structure["group"], cast.office) is True
    assert not TeachingAssignment.objects.current().filter(group=structure["group"], role="instructor").exists()
    row = TeachingAssignment.objects.get(group=structure["group"], faculty=cast.instructor)  # the row is kept, with its end date
    assert row.ended_on == timezone.localdate() and row.role == "instructor"
    event = events(structure["group"])[-1]
    assert event.changes["before"] == {"teacher": cast.instructor.display_name, "role": "instructor", "ended_on": ""}
    assert event.changes["after"] == {"teacher": "", "ended_on": timezone.localdate().isoformat()}
    assert Notification.objects.filter(user=cast.instructor.user, title__startswith="You no longer teach").exists()
    assert Notification.objects.filter(user=cast.coordinator, title__startswith="Teacher changed").exists()
    assert services.remove_teacher(structure["group"], cast.office) is False  # nobody left to remove


def test_replacing_the_instructor_ends_the_old_row_and_adds_a_new_one(structure, cast):
    services.assign_teacher(structure["group"], cast.other_teacher, cast.office)
    old = TeachingAssignment.objects.get(group=structure["group"], faculty=cast.instructor)
    assert old.ended_on == timezone.localdate()
    assert TeachingAssignment.objects.filter(group=structure["group"], faculty=cast.other_teacher, ended_on__isnull=True).count() == 1
    assert [a.faculty_id for a in TeachingAssignment.objects.current().filter(group=structure["group"], role="instructor")] == [cast.other_teacher.pk]


def test_putting_a_removed_teacher_back_opens_the_same_row_again_and_the_audit_keeps_both_stints(structure, cast):
    from modules.academics import access

    services.remove_teacher(structure["group"], cast.office)
    assert not access.instructs_group(cast.instructor.user, structure["group"])
    services.assign_teacher(structure["group"], cast.instructor, cast.office)
    assert access.instructs_group(cast.instructor.user, structure["group"])
    rows = TeachingAssignment.objects.filter(group=structure["group"], faculty=cast.instructor)
    assert rows.count() == 1 and rows.get().ended_on is None  # one row per teacher and group; it is open again
    taken_off, put_back = events(structure["group"])[-2:]
    assert taken_off.changes["after"]["ended_on"] == timezone.localdate().isoformat()
    assert put_back.changes["before"]["new_teacher_was_taken_off_on"] == timezone.localdate().isoformat()


def test_a_removed_teacher_loses_the_rights_the_assignment_gave(structure, cast):
    from modules.academics import access

    assert access.teaches_group(cast.tutor.user, structure["group"]) and access.instructs_group(cast.instructor.user, structure["group"])
    services.remove_teacher(structure["group"], cast.office, faculty=cast.tutor)
    assert not access.teaches_group(cast.tutor.user, structure["group"])
    assert access.instructs_group(cast.instructor.user, structure["group"])


def test_an_ended_assignment_gives_no_right_anywhere_and_a_future_end_date_still_does(structure, cast):
    """Every reader asks for current assignments: access checks, group lists, the teacher's own classes, notice groups."""
    from modules.academics import access, selectors
    from modules.notices.services import allowed_groups

    group, today = structure["group"], timezone.localdate()
    row = TeachingAssignment.objects.get(group=group, faculty=cast.instructor)
    row.ended_on = today + datetime.timedelta(days=3)
    row.save()
    assert access.instructs_group(cast.instructor.user, group) and list(selectors.groups_for_faculty(cast.instructor)) == [group]
    row.ended_on = today
    row.save()
    user = cast.instructor.user
    assert not access.teaches_group(user, group) and not access.instructs_group(user, group) and not access.teaches_offering(user, structure["offering"])
    assert not access.groups_taught(user, structure["offering"]).exists() and not access.groups_instructed(user, structure["offering"]).exists()
    assert list(selectors.groups_for_faculty(cast.instructor)) == [] and not allowed_groups(user).exists()
    assert not cast.instructor.assignments.current().exists() and cast.instructor.assignments.ended().count() == 1
    assert group.faculty_names() == cast.tutor.display_name  # the list of teachers shows only the people who teach it now


def test_the_pages_do_not_list_a_teacher_who_was_taken_off(client, cast, structure):
    services.remove_teacher(structure["group"], cast.office)
    client.force_login(cast.student.user)
    page = client.get(reverse("academics:my_subjects")).content.decode()
    assert cast.tutor.display_name in page and cast.instructor.display_name not in page
    client.force_login(cast.instructor.user)
    assert cast.group.label not in client.get(reverse("academics:my_teaching")).content.decode()


# --- the pages --------------------------------------------------------------------------------------------

PAGES = ["academics:structure", "academics:courses", "academics:offerings", "academics:calendar"]


@pytest.mark.parametrize("name", PAGES)
def test_office_staff_and_the_dean_read_the_structure_pages_and_nobody_else_does(client, cast, name):
    for person in (cast.office, cast.dean):
        client.force_login(person)
        assert client.get(reverse(name)).status_code == 200
    for person in (cast.admin, cast.coordinator, cast.instructor.user, cast.student.user, cast.outsider, cast.ended_coordinator):
        client.force_login(person)
        assert client.get(reverse(name)).status_code == 403


def test_the_dean_sees_no_change_buttons(client, cast, structure):
    client.force_login(cast.dean)
    assert "Set as current" not in client.get(reverse("academics:structure")).content.decode()
    assert "Create from programme structure" not in client.get(reverse("academics:offerings")).content.decode()
    assert "Save course" not in client.get(reverse("academics:course_edit", args=[structure["course"].pk])).content.decode()
    client.force_login(cast.office)
    assert "Set as current" in client.get(reverse("academics:structure")).content.decode()


def test_a_post_by_the_dean_changes_nothing(client, cast, structure, next_term):
    client.force_login(cast.dean)
    assert client.post(reverse("academics:structure"), {"action": "current_term", "term": str(next_term.pk)}).status_code == 403
    assert Term.current() == structure["term"]
    assert client.post(reverse("academics:offerings"), {"action": "assign", "group": str(structure["group"].pk), "faculty": str(cast.other_teacher.pk)}).status_code == 403
    assert TeachingAssignment.objects.current().get(group=structure["group"], role="instructor").faculty == cast.instructor
    course = structure["course"]
    assert client.post(reverse("academics:course_edit", args=[course.pk]), {"code": "HACKED", "title": "Hacked", "credits": 4, "course_type": "core"}).status_code == 403
    course.refresh_from_db()
    assert course.code == "MBABACC303"
    assert client.post(reverse("academics:calendar"), {"title": "Fake holiday", "kind": "holiday", "starts_on": "2026-10-20", "ends_on": "2026-10-20"}).status_code == 403
    assert not CalendarEvent.objects.exists()


def test_office_staff_assign_and_remove_through_the_page(client, cast, structure):
    client.force_login(cast.office)
    url = reverse("academics:offerings")
    assert client.post(url, {"action": "assign", "group": str(structure["group"].pk), "faculty": str(cast.other_teacher.pk)}).status_code == 302
    assert TeachingAssignment.objects.current().get(group=structure["group"], role="instructor").faculty == cast.other_teacher
    assert client.post(url, {"action": "assign", "group": str(structure["group"].pk), "faculty": ""}).status_code == 302
    assert not TeachingAssignment.objects.current().filter(group=structure["group"], role="instructor").exists()


def test_a_course_change_records_only_the_fields_that_changed(client, cast, structure):
    course = structure["course"]
    client.force_login(cast.office)
    client.post(reverse("academics:course_edit", args=[course.pk]), {"code": course.code, "title": "Artificial Intelligence, revised", "credits": course.credits or 4,
                                                                      "course_type": course.course_type or "core", "specialisation": "", "syllabus_url": ""})
    course.refresh_from_db()
    event = events(course)[-1]
    assert course.title == "Artificial Intelligence, revised"
    assert event.changes["before"]["title"] == "Artificial Intelligence and Machine Learning" and event.changes["after"]["title"] == "Artificial Intelligence, revised"
    assert "code" not in event.changes["before"]


def test_a_new_batch_and_a_calendar_date_are_audited_with_their_values(client, cast, structure):
    client.force_login(cast.office)
    client.post(reverse("academics:structure"), {"action": "batch", "programme": str(structure["programme"].pk), "label": "2026-28", "intake_year": 2026,
                                                  "expected_end_year": 2028, "sections": "A, B"})
    batch = Batch.objects.get(label="2026-28", programme=structure["programme"])
    assert events(batch)[-1].changes["after"]["sections"] == ["A", "B"]
    client.post(reverse("academics:calendar"), {"title": "Diwali", "kind": "holiday", "starts_on": "2026-11-08", "ends_on": "2026-11-09"})
    holiday = CalendarEvent.objects.get(title="Diwali")
    assert events(holiday)[-1].changes["before"] is None and events(holiday)[-1].changes["after"]["title"] == "Diwali"


def test_the_course_quick_find_goes_to_office_staff_and_the_dean_only(rf, cast, structure):
    from modules.academics.module import AcademicsModule

    request = rf.get("/portal/find/")
    results = {}
    for name, person in (("office", cast.office), ("dean", cast.dean), ("student", cast.student.user), ("teacher", cast.instructor.user), ("admin", cast.admin)):
        request.user = person
        results[name] = AcademicsModule().portal_search("MBABACC303", request)
    assert results["office"] and results["dean"] and not results["student"] and not results["teacher"] and not results["admin"]
