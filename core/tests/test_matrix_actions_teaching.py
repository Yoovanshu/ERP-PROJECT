"""The permission matrix, action by action: marks, registers, leave, timetable, electives, academic structure, notices and student lists.

Each test is named after the matrix row it checks. The right person succeeds, and each kind of wrong person is refused by the real service
or view (the refusal is `PermissionDenied`, a 403 page, or a readable problem, never a silent success). Many of these are checked deeper
inside the module's own tests; this file is the one place that shows the matrix is enforced.
"""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core import approvals
from core.models import AuditEvent
from modules.academics import services as structure_services
from modules.academics.models import Term, TeachingAssignment
from modules.assessments import selectors, services as marks
from modules.assessments.models import ComponentRelease, Mark
from modules.attendance import registers, services as attendance
from modules.attendance.models import AttendanceRecord, LeaveRequest, RegisterReopen
from modules.timetable import classes, services as timetable
from modules.timetable.models import ClassSession

from .matrix_world import sign_in


def refused(call, who, exception=PermissionDenied):
    """Every person in `who` is refused by `call(person)`."""
    for key, person in who.items():
        with pytest.raises(exception):
            call(person)


@pytest.fixture
def component(world):
    return marks.save_component(world.structure["offering"], world.cast.instructor.user, "Class test", 20, 100)


def cell(student, component, text):
    return {(str(student.pk), str(component.pk)): text}


def people(world, *keys):
    return {key: getattr(world.cast, key, None) or world.people[key].user for key in keys}


# --- marks -----------------------------------------------------------------------------------------------------

def test_marks_only_the_groups_teacher_enters(world, component):
    cast, offering = world.cast, world.structure["offering"]
    assert marks.save_grid(offering, cast.instructor.user, cell(cast.student, component, "15")) == 1
    assert marks.save_grid(offering, cast.tutor.user, cell(cast.student, component, "16")) == 1
    with pytest.raises(marks.MarksProblem):  # a teacher of another group of the course
        marks.save_grid(offering, cast.other_teacher.user, cell(cast.student, component, "17"))
    refused(lambda person: marks.save_grid(offering, person, cell(cast.student, component, "18")),
            people(world, "coordinator", "office", "dean", "admin", "outsider"))
    assert Mark.objects.get(student=cast.student, component=component).marks == 16  # the latest valid entry stands


def test_a_teacher_taken_off_the_group_loses_mark_entry_at_once_and_the_row_and_audit_remain(world, component):
    cast, offering, group = world.cast, world.structure["offering"], world.structure["group"]
    structure_services.remove_teacher(group, cast.office, faculty=cast.tutor)
    with pytest.raises(PermissionDenied):
        marks.save_grid(offering, cast.tutor.user, cell(cast.student, component, "12"))
    assert TeachingAssignment.objects.get(group=group, faculty=cast.tutor).ended_on == timezone.localdate()  # the row is kept
    event = AuditEvent.objects.filter(object_type="academics.TeachingGroup", object_id=str(group.pk)).latest("at")
    assert event.changes["before"]["teacher"] == cast.tutor.display_name and event.changes["after"]["ended_on"] == timezone.localdate().isoformat()
    assert marks.save_grid(offering, cast.instructor.user, cell(cast.student, component, "14")) == 1  # the others still enter marks


def test_marks_are_released_only_by_the_groups_instructor(world, component):
    cast = world.cast
    marks.save_grid(world.structure["offering"], cast.instructor.user, cell(cast.student, component, "15"))
    refused(lambda person: marks.release(component, person), people(world, "coordinator", "office", "dean", "admin", "outsider"))
    refused(lambda person: marks.release(component, person), {"tutor": cast.tutor.user})
    assert marks.release(component, cast.instructor.user) == [cast.group]
    assert ComponentRelease.objects.count() == 1


def test_marks_are_locked_and_unlocked_only_by_the_coordinator_in_scope(world, component):
    cast, offering = world.cast, world.structure["offering"]
    outside = people(world, "other_coordinator", "ended_coordinator", "office", "dean", "admin", "outsider")
    refused(lambda person: marks.lock(offering, person), {**outside, "instructor": cast.instructor.user, "tutor": cast.tutor.user})
    marks.lock(offering, cast.coordinator, "Final")
    refused(lambda person: marks.unlock(offering, person, "A change"), {**outside, "instructor": cast.instructor.user})
    marks.unlock(offering, cast.coordinator, "A correction is needed")
    with pytest.raises(PermissionDenied):  # a coordinator never enters marks
        marks.save_grid(offering, cast.coordinator, cell(cast.student, component, "15"))


def test_office_staff_and_the_dean_read_only_released_marks(world, component):
    cast, offering = world.cast, world.structure["offering"]
    marks.save_grid(offering, cast.instructor.user, cell(cast.student, component, "15"))
    for person in (cast.office, cast.dean):
        _, rows = selectors.grid(offering, person)
        assert all(not row["marks"] for row in rows)  # drafts stay hidden
    marks.release(component, cast.instructor.user)
    _, rows = selectors.grid(offering, cast.office)
    assert any(row["marks"] for row in rows)
    assert not marks.rules.can_open(cast.admin, offering) and not marks.rules.can_export(cast.dean, offering)


# --- attendance registers and leave -------------------------------------------------------------------------------------------

@pytest.fixture
def session(world, aware):
    return ClassSession.objects.create(group=world.structure["group"], date=timezone.localdate(), starts_at=aware(0, "00:05"), ends_at=aware(0, "00:10"))


def test_the_groups_teacher_edits_the_register_and_no_one_else_does(world, session):
    cast = world.cast
    assert registers.save_register(session, {str(cast.student.pk): "absent"}, cast.instructor.user)["absent"] == 1
    refused(lambda person: registers.save_register(session, {str(cast.student.pk): "present"}, person),
            people(world, "coordinator", "other_coordinator", "ended_coordinator", "office", "dean", "admin", "outsider"))
    refused(lambda person: registers.save_register(session, {}, person), {"other teacher": cast.other_teacher.user})
    assert AttendanceRecord.objects.get(student=cast.student, session=session).status == "absent"


def test_a_coordinator_unlocks_a_register_for_the_teacher_after_the_window_and_the_teacher_cannot_unlock_it(world, session):
    cast = world.cast
    ClassSession.objects.filter(pk=session.pk).update(starts_at=timezone.now() - datetime.timedelta(days=5, hours=2), ends_at=timezone.now() - datetime.timedelta(days=5))
    session.refresh_from_db()
    refused(lambda person: registers.reopen_register(session, person, "Missed it"),
            {**people(world, "other_coordinator", "ended_coordinator", "office", "dean", "admin"), "instructor": cast.instructor.user})
    assert registers.reopen_register(session, cast.coordinator, "The teacher was ill").reopened_by == cast.coordinator
    assert registers.save_register(session, {}, cast.instructor.user)  # the teacher marks it, inside the time limit
    with pytest.raises(PermissionDenied):
        registers.save_register(session, {}, cast.coordinator)  # the coordinator still does not mark
    assert RegisterReopen.objects.count() == 1


def make_leave(world, student=None):
    student = student or world.cast.student
    today = timezone.localdate()
    return attendance.submit_leave(student, "medical", today, today, "Fever", user=student.user)


def test_leave_is_approved_only_by_the_coordinator_of_the_students_programme(world):
    cast = world.cast
    leave = make_leave(world)
    others = people(world, "other_coordinator", "ended_coordinator", "office", "dean", "admin", "outsider")
    refused(lambda person: approvals.decide(person, leave, "approve"), {**others, "requester": cast.student.user, "teacher": cast.instructor.user})
    assert approvals.decide(cast.coordinator, leave, "approve") == "approved"
    assert LeaveRequest.objects.get(pk=leave.pk).status == "approved"


def test_a_leave_request_by_the_requester_who_is_also_a_coordinator_is_refused_to_that_person(world):
    cast = world.cast
    cast.student.user.role_assignments.create(role_id="programme_coordinator", scope_type="programme", scope_id=str(cast.student.programme_id))
    cast.student.user.clear_role_cache()
    leave = make_leave(world)
    assert approvals.can_act(cast.student.user, leave) is False and approvals.can_act(cast.coordinator, leave) is True


def test_a_coordinator_outside_the_programme_cannot_decide_leave_on_the_page(world, client):
    leave = make_leave(world)
    sign_in(client, world.cast.other_coordinator)
    client.post(reverse("attendance:leave_decide", args=[leave.pk]), {"decision": "approve"})
    assert LeaveRequest.objects.get(pk=leave.pk).status == "pending"
    for person in (world.cast.office, world.cast.dean, world.cast.admin):
        sign_in(client, person)
        assert client.post(reverse("attendance:leave_decide", args=[leave.pk]), {"decision": "approve"}).status_code in (302, 403)
    assert LeaveRequest.objects.get(pk=leave.pk).status == "pending"


def test_a_student_writes_only_their_own_leave_request(world, client):
    sign_in(client, world.cast.student.user)
    today = timezone.localdate().isoformat()
    client.post(reverse("attendance:leave"), {"kind": "medical", "from_date": today, "to_date": today, "reason": "Fever", "student": str(world.cast.student2.pk)})
    assert [row.student for row in LeaveRequest.objects.all()] == [world.cast.student]
    for key in ("faculty", "office_staff", "dean", "super_admin"):
        sign_in(client, world.people[key].user)
        assert client.post(reverse("attendance:leave"), {"kind": "medical", "from_date": today, "to_date": today, "reason": "x"}).status_code == 403
    assert LeaveRequest.objects.count() == 1


# --- the timetable ------------------------------------------------------------------------------------------------------

@pytest.fixture
def tomorrow(world, aware):
    return ClassSession.objects.create(group=world.structure["group"], date=timezone.localdate() + datetime.timedelta(days=1),
                                       starts_at=aware(1, "10:00"), ends_at=aware(1, "11:00"))


def test_a_teacher_moves_or_cancels_only_their_own_class_and_office_staff_any_class(world, tomorrow):
    cast = world.cast
    refused(lambda person: classes.cancel(tomorrow, person, "No"), {**people(world, "coordinator", "dean", "admin", "outsider"), "other teacher": cast.other_teacher.user})
    classes.cancel(tomorrow, cast.instructor.user, "I am ill")
    assert ClassSession.objects.get(pk=tomorrow.pk).status == "cancelled"
    other = ClassSession.objects.create(group=cast.group2, date=tomorrow.date, starts_at=tomorrow.starts_at, ends_at=tomorrow.ends_at)
    classes.cancel(other, cast.office, "The hall is closed")  # office staff change a class of any group
    assert ClassSession.objects.get(pk=other.pk).status == "cancelled"


def test_timetable_drafts_are_written_by_the_coordinator_for_their_programme_and_published_by_the_office(world):
    cast, structure = world.cast, world.structure
    today = timezone.localdate()

    def draft(person, programme):
        return timetable.create_version(structure["term"], "Draft", today, user=person, programme=programme)

    own = draft(cast.coordinator, structure["programme"])
    assert own.programme == structure["programme"]
    refused(lambda person: draft(person, structure["programme"]), {**people(world, "other_coordinator", "ended_coordinator", "dean", "admin", "outsider"),
                                                                    "teacher": cast.instructor.user})
    with pytest.raises(PermissionDenied):
        draft(cast.coordinator, structure["mcom"])  # not their programme
    refused(lambda person: timetable.publish(own, person), people(world, "coordinator", "dean", "admin"))
    timetable.publish(own, cast.office)
    assert type(own).objects.get(pk=own.pk).status == "published"
    assert draft(cast.office, None).programme is None  # only office staff start a whole-department draft


# --- electives, structure, catalogue and calendar ------------------------------------------------------------------------

@pytest.fixture
def window(world):
    from modules.electives.models import ElectiveWindow

    structure = world.structure
    item = ElectiveWindow.objects.create(title="MBA electives", term=structure["term"], programme=structure["programme"], status="draft",
                                         opens_at=timezone.now() - datetime.timedelta(days=1), closes_at=timezone.now() + datetime.timedelta(days=3),
                                         picks=1, min_choices=1, max_choices=2)
    item.batches.set([structure["batch"]])
    return item


def test_elective_windows_are_run_by_the_coordinator_of_the_programme_and_the_office(world, window):
    from modules.electives import windows

    cast = world.cast
    refused(lambda person: windows.change_status(window, "open", person),
            {**people(world, "other_coordinator", "ended_coordinator", "dean", "admin", "outsider"), "teacher": cast.instructor.user})
    assert windows.change_status(window, "open", cast.coordinator).status == "open"
    assert windows.change_status(window, "close", cast.office).status == "closed"


def test_the_academic_structure_is_written_by_office_staff_and_only_read_by_the_dean(world, client):
    cast, group = world.cast, world.structure["group"]
    refused(lambda person: structure_services.assign_teacher(group, cast.other_teacher, person),
            {**people(world, "coordinator", "dean", "admin", "outsider"), "teacher": cast.instructor.user})
    structure_services.assign_teacher(group, cast.other_teacher, cast.office)
    assert TeachingAssignment.objects.current().get(group=group, role="instructor").faculty == cast.other_teacher
    sign_in(client, cast.dean)
    assert client.get(reverse("academics:structure")).status_code == 200
    assert client.post(reverse("academics:structure"), {"action": "current_term", "term": str(world.structure["term"].pk)}).status_code == 403
    assert Term.current() == world.structure["term"]


def test_the_course_catalogue_and_calendar_are_written_by_the_office_and_read_by_the_dean(world, client):
    cast = world.cast
    event = {"title": "Diwali", "kind": "holiday", "starts_on": "2026-11-08", "ends_on": "2026-11-09"}
    for person in (cast.dean, cast.coordinator, cast.admin, cast.instructor.user, cast.student.user):
        sign_in(client, person)
        assert client.post(reverse("academics:calendar"), event).status_code == 403, person
    sign_in(client, cast.dean)
    assert client.get(reverse("academics:calendar")).status_code == 200 and client.get(reverse("academics:courses")).status_code == 200
    sign_in(client, cast.office)
    assert client.post(reverse("academics:calendar"), event).status_code == 302


# --- portal notices and student lists ---------------------------------------------------------------------------------

def test_faculty_send_portal_notices_only_to_the_groups_they_teach(world, client):
    from modules.notices.models import Notice

    cast, group = world.cast, world.structure["group"]
    sign_in(client, cast.instructor.user)
    client.post("/portal/notices/new/", {"title": "Class moved", "category": "general", "summary": "x", "body": "y", "groups": [str(group.pk)]})
    assert Notice.objects.get(title="Class moved").audience == {"groups": [str(group.pk)]}
    client.post("/portal/notices/new/", {"title": "To another group", "category": "general", "summary": "x", "body": "y", "groups": [str(cast.group2.pk)]})
    client.post("/portal/notices/new/", {"title": "To everyone", "category": "general", "summary": "x", "body": "y", "is_public": "on"})
    assert not Notice.objects.filter(title__in=["To another group", "To everyone"]).exists()
    for person in (cast.student.user, cast.admin, cast.outsider):
        sign_in(client, person)
        assert client.get("/portal/notices/new/").status_code == 403


def test_a_coordinator_reads_only_their_programmes_students_in_a_short_record(world, client):
    cast = world.cast
    sign_in(client, cast.coordinator, "faculty")
    page = client.get(reverse("people:students")).content.decode()
    assert cast.student.full_name in page and cast.student2.full_name not in page
    own = client.get(reverse("people:student_detail", args=[cast.student.pk]))
    assert own.status_code == 200 and cast.student.email not in own.content.decode()  # no contact details
    assert client.get(reverse("people:student_detail", args=[cast.student2.pk])).status_code == 403
    assert client.post(reverse("people:student_detail", args=[cast.student.pk]), {"status": "withdrawn", "reason": "x"}).status_code == 403
    sign_in(client, cast.office)
    assert cast.student.email in client.get(reverse("people:student_detail", args=[cast.student.pk])).content.decode()
    assert client.post(reverse("people:student_detail", args=[cast.student.pk]), {"status": "on_leave", "reason": "Medical leave"}).status_code == 302
    cast.student.refresh_from_db()
    assert cast.student.status == "on_leave"  # office staff write the record
    sign_in(client, cast.dean)
    assert client.get(reverse("people:student_detail", args=[cast.student2.pk])).status_code == 200
    assert client.post(reverse("people:student_detail", args=[cast.student2.pk]), {"status": "withdrawn", "reason": "x"}).status_code == 403
    for person in (cast.admin, cast.instructor.user, cast.student.user, cast.ended_coordinator):
        sign_in(client, person)
        assert client.get(reverse("people:student_detail", args=[cast.student2.pk])).status_code == 403, person
