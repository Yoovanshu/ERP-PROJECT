"""Leave: the coordinator of the student's programme decides, nobody else does, and each role reads only what it should."""
import pytest
from django.utils import timezone

from core import approvals
from core.seed import seed_policies
from modules.attendance import services
from modules.attendance.models import AttendanceRecord


@pytest.fixture
def policies(db, roles):
    seed_policies()


@pytest.fixture
def leaves(policies, cast):
    """One request from a student of MBA (BA) and one from a student of M.Com, both waiting."""
    today = timezone.localdate()
    mba = services.submit_leave(cast.student, "medical", today, today, "Fever", user=cast.student.user)
    mcom = services.submit_leave(cast.student2, "on_duty", today, today, "Debate", user=cast.student2.user)
    return mba, mcom


def test_the_coordinator_of_the_students_programme_decides_and_the_other_coordinator_cannot(cast, leaves):
    mba, mcom = leaves
    assert approvals.can_act(cast.coordinator, mba) and not approvals.can_act(cast.other_coordinator, mba)
    assert approvals.can_act(cast.other_coordinator, mcom) and not approvals.can_act(cast.coordinator, mcom)


@pytest.mark.parametrize("who", ["office", "dean", "admin", "outsider", "ended_coordinator", "instructor"])
def test_nobody_else_decides_a_leave_request(cast, leaves, who):
    person = getattr(cast, who)
    assert approvals.can_act(getattr(person, "user", person), leaves[0]) is False


def test_the_student_never_decides_their_own_request(cast, leaves):
    cast.student.user.role_assignments.create(role_id="programme_coordinator", scope_type="programme", scope_id=str(cast.student.programme_id))
    cast.student.user.clear_role_cache()
    assert approvals.can_act(cast.student.user, leaves[0]) is False


def test_a_decision_by_a_coordinator_outside_the_programme_is_refused_and_changes_nothing(client, cast, leaves):
    from django.urls import reverse

    mba, _ = leaves
    client.force_login(cast.other_coordinator)
    client.post(reverse("attendance:leave_decide", args=[mba.pk]), {"decision": "approve"})
    mba.refresh_from_db()
    assert mba.status == "pending" and not AttendanceRecord.objects.exists()


def test_the_queue_for_a_coordinator_holds_only_requests_they_can_decide(cast, leaves):
    mine, watching, _ = services.leave_queue(cast.coordinator)
    assert [x.pk for x in mine] == [leaves[0].pk] and watching == []


def test_office_staff_and_the_dean_watch_every_pending_request_and_decide_none(cast, leaves):
    for person in (cast.office, cast.dean):
        mine, watching, _ = services.leave_queue(person)
        assert mine == [] and {x.pk for x in watching} == {leaves[0].pk, leaves[1].pk}


def test_recently_decided_shows_a_coordinator_only_their_own_programmes(cast, leaves):
    mba, mcom = leaves
    approvals.decide(cast.coordinator, mba, "approve")
    approvals.decide(cast.other_coordinator, mcom, "reject", "Not for this")
    _, _, recent = services.leave_queue(cast.coordinator)
    assert [x.pk for x in recent] == [mba.pk]
    _, _, recent = services.leave_queue(cast.other_coordinator)
    assert [x.pk for x in recent] == [mcom.pk]


def test_office_staff_and_the_dean_read_every_recently_decided_request(cast, leaves):
    mba, mcom = leaves
    approvals.decide(cast.coordinator, mba, "approve")
    approvals.decide(cast.other_coordinator, mcom, "reject", "Not for this")
    for person in (cast.office, cast.dean):
        assert {x.pk for x in services.leave_queue(person)[2]} == {mba.pk, mcom.pk}


def test_a_coordinator_who_has_lost_the_role_sees_nothing(cast, leaves):
    approvals.decide(cast.coordinator, leaves[0], "approve")
    assert services.leave_queue(cast.ended_coordinator) == ([], [], [])


def test_approving_leave_that_changes_a_saved_register_records_the_old_and_new_status(cast, leaves, structure, aware):
    from core.models import AuditEvent
    from modules.attendance import registers
    from modules.timetable.models import ClassSession

    session = ClassSession.objects.create(group=structure["group"], date=timezone.localdate(), starts_at=aware(0, "00:05"), ends_at=aware(0, "00:10"))
    registers.save_register(session, {str(cast.student.pk): "absent"}, cast.instructor.user)
    approvals.decide(cast.coordinator, leaves[0], "approve")
    event = AuditEvent.objects.filter(object_type="attendance.LeaveRequest", object_id=str(leaves[0].pk), action="update").latest("at")
    assert event.changes == {"before": {str(session.pk): "absent"}, "after": {str(session.pk): "medical"}}
    assert AttendanceRecord.objects.get(student=cast.student, session=session).status == "medical"
