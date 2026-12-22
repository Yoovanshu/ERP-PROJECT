"""The approval engine's two rules: nobody approves their own request, and nobody (a Django superuser included) skips a step.

Also: waiting-request notifications reach only the people who hold the step's role today, never a party to the request.
"""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from core import approvals
from core.models import ApprovalPolicy, ApprovalStep, Notification, RoleAssignment, User
from core.seed import seed_policies
from modules.attendance import services as attendance
from modules.attendance.models import LeaveRequest
from modules.bookings import services as bookings
from modules.bookings.models import BookingRequest
from modules.services.models import ServiceRequest


@pytest.fixture
def policies(db, roles):
    seed_policies()


def booking_by(user, venue, aware, title="Faculty meeting"):
    return bookings.request_booking(user, venue, aware(2, "10:00"), aware(2, "11:00"), title, kind="meeting")


def waiting_notes(user):
    return list(Notification.objects.filter(user=user, kind="booking"))


@pytest.fixture
def three_step_chain(db, roles):
    """Office staff, then the Dean, then a faculty advisor (for any body): three steps with three different roles."""
    policy = ApprovalPolicy.objects.create(key="three-steps", name="Three steps")
    for order, (label, role) in enumerate([("Office", "office_staff"), ("Dean", "dean"), ("Advisor", "faculty_advisor")], start=1):
        ApprovalStep.objects.create(policy=policy, order=order, label=label, role_id=role, scope="any")
    return policy


# --- nobody approves their own request -----------------------------------------------------------------

def test_a_requester_is_refused_at_every_step_even_when_they_hold_every_role(three_step_chain, make_user, venue, aware):
    requester = make_user("everything@test.example", "faculty", "office_staff", "dean", "faculty_advisor")
    colleague = make_user("colleague@test.example", "office_staff", "dean", "faculty_advisor")
    booking = BookingRequest(requester=requester, venue=venue, title="Own hall request", starts_at=aware(2, "10:00"), ends_at=aware(3, "11:00"))
    approvals.start(booking, policy=three_step_chain)
    for step in (1, 2, 3):
        booking.current_step = step
        assert approvals.can_act(requester, booking) is False, f"requester was allowed at step {step}"
        assert approvals.can_act(colleague, booking) is True


def test_deciding_your_own_request_raises_and_records_nothing(policies, make_user, venue, aware):
    office_requester = make_user("clerk@test.example", "faculty", "office_staff")
    booking = booking_by(office_requester, venue, aware)
    with pytest.raises(PermissionDenied):
        approvals.decide(office_requester, booking, "approve")
    result, error = approvals.decide_from_post(type("R", (), {"user": office_requester, "POST": {"decision": "approve"}})(), booking)
    assert result is None and error
    assert booking.approval_history().count() == 0


def test_another_office_user_can_still_approve(policies, make_user, venue, aware):
    clerk = make_user("clerk@test.example", "faculty", "office_staff")
    other = make_user("other@test.example", "office_staff")
    booking = booking_by(clerk, venue, aware)
    assert approvals.decide(other, booking, "approve") == "approved"


def test_the_student_a_request_is_about_may_not_decide_it_either(policies, student, structure, make_user):
    student.user.role_assignments.create(role_id="programme_coordinator", scope_type="programme", scope_id=str(structure["programme"].pk))
    student.user.clear_role_cache()
    assert student.user.has_role("programme_coordinator")
    other = make_user("coord@test.example", "faculty", "programme_coordinator", scope={"programme_coordinator": ("programme", structure["programme"].pk)})
    leave = attendance.submit_leave(student, "medical", timezone.localdate(), timezone.localdate(), "Fever", user=student.user)
    assert student.user.id in leave.approval_parties()
    assert approvals.can_act(student.user, leave) is False
    assert approvals.can_act(other, leave) is True


def test_the_default_finds_the_requester_of_every_approvable_model(student, structure, venue, make_user):
    """LeaveRequest and ServiceRequest name the student (student.user); BookingRequest names `requester`."""
    user = make_user("req@test.example", "faculty")
    assert LeaveRequest(student=student).approval_parties() == {student.user_id}
    assert ServiceRequest(student=student).approval_parties() == {student.user_id}
    assert BookingRequest(requester=user, venue=venue).approval_parties() == {user.id}
    assert BookingRequest(venue=venue).approval_parties() == set()


def test_the_default_reads_the_common_requester_fields_and_follows_dotted_names():
    from types import SimpleNamespace as Row

    parties = approvals.ApprovableMixin.approval_parties
    assert parties(Row(requested_by_id=1, created_by_id=2, submitted_by_id=3, user_id=4, applicant_id=5)) == {1, 2, 3, 4, 5}
    assert parties(Row(scholar=Row(student=Row(user_id=9)))) == {9}
    assert parties(Row(student=None)) == set()
    assert parties(Row()) == set()


# --- nobody skips a step -------------------------------------------------------------------------------

def test_a_django_superuser_cannot_act_on_a_step_whose_role_they_do_not_hold(policies, make_user, venue, aware):
    maintainer = User.objects.create_superuser(email="maint@test.example", password="x", first_name="Mina")
    booking = booking_by(make_user("faculty2@test.example", "faculty"), venue, aware)
    assert approvals.can_act(maintainer, booking) is False
    with pytest.raises(PermissionDenied):
        approvals.decide(maintainer, booking, "approve")


def test_a_superuser_who_also_holds_the_role_may_act_like_anyone_else(policies, make_user, venue, aware):
    maintainer = User.objects.create_superuser(email="maint@test.example", password="x", first_name="Mina")
    booking = booking_by(make_user("faculty2@test.example", "faculty"), venue, aware)
    RoleAssignment.objects.create(user=maintainer, role_id="office_staff")
    maintainer.clear_role_cache()
    assert approvals.can_act(maintainer, booking) is True


def test_a_super_admin_cannot_act_on_an_office_step(policies, make_user, venue, aware):
    admin = make_user("admin@test.example", "super_admin")
    booking = booking_by(make_user("faculty2@test.example", "faculty"), venue, aware)
    assert approvals.can_act(admin, booking) is False


def test_a_dean_step_cannot_be_acted_on_by_office_staff(policies, student, make_user):
    office = make_user("clerk@test.example", "office_staff")
    dean = make_user("dean@test.example", "dean")
    request = ServiceRequest(student=student)
    approvals.start(request, policy_key="certificate-dean")
    request.current_step = 2
    assert approvals.can_act(office, request) is False
    assert approvals.can_act(dean, request) is True
    request.current_step = 1
    assert approvals.can_act(office, request) is True and approvals.can_act(dean, request) is False


def test_the_step_form_does_not_offer_the_super_admin_role(roles):
    from core.forms import ApprovalStepForm

    offered = set(ApprovalStepForm().fields["role"].queryset.values_list("key", flat=True))
    assert "super_admin" not in offered and {"office_staff", "dean"} <= offered


# --- who is told that a request is waiting --------------------------------------------------------------

def test_only_people_who_hold_the_role_now_are_told(policies, make_user, venue, aware):
    today = timezone.localdate()
    current = make_user("current@test.example", "office_staff")
    ended = make_user("ended@test.example")
    RoleAssignment.objects.create(user=ended, role_id="office_staff", valid_until=today - datetime.timedelta(days=1))
    future = make_user("future@test.example")
    RoleAssignment.objects.create(user=future, role_id="office_staff", valid_from=today + datetime.timedelta(days=2))
    off = make_user("off@test.example", "office_staff")
    off.is_active = False
    off.save()
    maintainer = User.objects.create_superuser(email="maint@test.example", password="x", first_name="Mina")
    booking_by(make_user("faculty2@test.example", "faculty"), venue, aware)
    assert len(waiting_notes(current)) == 1
    for person in (ended, future, off, maintainer):
        assert waiting_notes(person) == []


def test_a_party_to_the_request_is_not_told_it_is_waiting_for_them(policies, make_user, venue, aware):
    clerk = make_user("clerk@test.example", "faculty", "office_staff")
    other = make_user("other@test.example", "office_staff")
    booking_by(clerk, venue, aware)
    assert waiting_notes(clerk) == [] and len(waiting_notes(other)) == 1


def test_a_scoped_step_tells_only_the_people_of_that_scope(policies, student, structure, make_user):
    mine = make_user("coord@test.example", "faculty", "programme_coordinator", scope={"programme_coordinator": ("programme", structure["programme"].pk)})
    elsewhere = make_user("coord-mcom@test.example", "faculty", "programme_coordinator", scope={"programme_coordinator": ("programme", structure["mcom"].pk)})
    leave = attendance.submit_leave(student, "medical", timezone.localdate(), timezone.localdate(), "Fever", user=student.user)
    assert approvals.approvers_for_current_step(leave) == [mine]
    assert elsewhere not in approvals.approvers_for_current_step(leave)


# --- changing a chain while requests wait ---------------------------------------------------------------

def test_requests_waiting_at_a_step_are_counted_across_every_kind_of_request(policies, make_user, venue, aware):
    booking = booking_by(make_user("faculty2@test.example", "faculty"), venue, aware)
    step = ApprovalStep.objects.get(policy__key="faculty-booking", order=1)
    assert approvals.requests_waiting_at(step) == 1
    approvals.decide(make_user("clerk@test.example", "office_staff"), booking, "approve")
    assert approvals.requests_waiting_at(step) == 0
