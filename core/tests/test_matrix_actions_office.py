"""The permission matrix, action by action: halls, the service desk, fees and waivers, placements, directory records and reports.

Each test is named after the matrix row it checks. The right person succeeds, and each kind of wrong person is refused by the real service
or view. Restricted data, grievances, ethics and the PhD are in `test_matrix_actions_cases.py`.
"""
import datetime
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core import approvals
from core.models import ApprovalPolicy, AuditEvent
from modules.bookings import services as bookings
from modules.fees import services as fees, waivers
from modules.fees.models import FeeHead, FeeRecord, FeeSchedule
from modules.people.models import Faculty, Staff
from modules.placements import services as placements
from modules.placements.models import PlacementSeason
from modules.services import access as desk_access, services as desk
from modules.services.models import DocumentTemplate, IssuedDocument, ServiceType
from modules.services.seed import seed_reference

from .matrix_world import sign_in
from .test_matrix_actions_teaching import refused


# --- halls and hall requests -----------------------------------------------------------------------------------

def test_a_hall_request_is_approved_by_the_bodys_advisor_then_the_office_and_never_by_its_requester(world, aware):
    w, advisor = world, world.people["faculty_advisor"].user
    booking = bookings.request_booking(w.bearer.user, w.venue, aware(2, "10:00"), aware(2, "11:00"), "Talk", kind="event", body=w.body)
    for key in ("student", "office_bearer", "faculty", "programme_coordinator", "office_staff", "dean", "super_admin", "ended_office_staff"):
        assert approvals.can_act(w.people[key].user, booking) is False, key  # the first step is the advisor of this body
    other = w.make_user("advisor2@test.example", "faculty")
    elsewhere = bookings.StudentBody.objects.create(name="Drama Club", kind="club")
    bookings.set_advisor(elsewhere, Faculty.objects.create(user=other, full_name="Ravi Other", designation="professor", is_public=False))
    assert approvals.can_act(other, booking) is False  # an advisor of another body
    assert approvals.decide(advisor, booking, "approve") == "next"
    assert approvals.can_act(w.cast.office, booking) and not approvals.can_act(w.cast.dean, booking) and not approvals.can_act(w.bearer.user, booking)
    assert approvals.decide(w.cast.office, booking, "approve") == "approved"


def test_office_staff_cannot_approve_their_own_hall_request_and_another_clerk_can(world, aware):
    w = world
    own = bookings.request_booking(w.cast.office, w.venue, aware(3, "10:00"), aware(3, "11:00"), "Staff meeting", kind="meeting")
    clerk = w.make_user("clerk2@test.example", "office_staff", first_name="Divya")
    assert approvals.can_act(w.cast.office, own) is False
    refused(lambda person: approvals.decide(person, own, "approve"), {"requester": w.cast.office, "dean": w.cast.dean, "admin": w.cast.admin})
    assert approvals.decide(clerk, own, "approve") == "approved"


def test_halls_are_written_by_office_staff_and_read_by_the_dean(world, client):
    sign_in(client, world.cast.office)
    assert client.get(reverse("spaces:hall_new")).status_code == 200
    sign_in(client, world.cast.dean)
    assert client.get(reverse("spaces:halls")).status_code == 200
    assert client.get(reverse("spaces:hall_new")).status_code == 403
    assert client.get(reverse("spaces:hall_edit", args=[world.venue.pk])).status_code == 403
    sign_in(client, world.cast.admin)
    assert client.get(reverse("spaces:halls")).status_code == 403


# --- the service desk ------------------------------------------------------------------------------------------

@pytest.fixture
def types(world, monkeypatch):
    seed_reference()
    monkeypatch.setattr(desk, "profile_values", lambda student: {"fathers_name": "Ravi Rao", "date_of_birth": "2003-05-12", "gender": "Female"})
    monkeypatch.setattr(desk, "missing_for", lambda student, stype: [])
    monkeypatch.setattr(desk, "pdf_bytes", lambda html: b"%PDF-1.4 test")
    return {t.key: t for t in ServiceType.objects.all()}


def test_a_service_request_is_approved_and_issued_by_office_staff_and_never_for_their_own_request(world, types):
    cast = world.cast
    request = desk.submit_request(cast.student, types["bonafide"], "Passport application", {}, cast.student.user)
    for person in (cast.dean, cast.admin, cast.instructor.user, cast.coordinator, cast.outsider, cast.student.user):
        assert approvals.can_act(person, request) is False
    assert approvals.can_act(cast.office, request) is True
    own = desk.submit_request(cast.student2, types["bonafide"], "Passport application", {}, cast.student2.user)
    cast.student2.user.role_assignments.create(role_id="office_staff")  # a member of the office asks for their own letter
    cast.student2.user.clear_role_cache()
    assert approvals.can_act(cast.student2.user, own) is False and approvals.can_act(cast.office, own) is True
    with pytest.raises(PermissionDenied):
        desk.issue_document(own, cast.student2.user)
    approvals.decide(cast.office, own, "approve")
    assert IssuedDocument.objects.get(request=own).issued_by == cast.office


def test_only_the_dean_edits_the_chain_of_a_kind_of_request_and_office_staff_edit_the_rest(world, types, client):
    cast, stype = world.cast, types["bonafide"]
    names = {"name", "approval_policy", "auto_issue", "template"}
    assert desk_access.editable_type_fields(cast.dean, names) == {"approval_policy", "auto_issue"}
    assert desk_access.editable_type_fields(cast.office, names) == {"name", "template"}
    for person in (cast.admin, cast.student.user, cast.instructor.user, cast.coordinator):
        assert desk_access.editable_type_fields(person, names) == set()
    two_step = ApprovalPolicy.objects.get(key="certificate-dean")
    data = {"name": stype.name, "key": stype.key, "description": stype.description, "icon": stype.icon, "tone": stype.tone, "template": str(stype.template_id or ""),
            "approval_policy": str(stype.approval_policy_id), "target_days": stype.target_days, "serial_prefix": stype.serial_prefix, "order": stype.order,
            "is_active": "on", "purposes_text": "\n".join(stype.purposes), "questions_text": "", "keys_text": ", ".join(stype.required_field_keys)}
    url = reverse("services:type_edit", args=[stype.pk])
    sign_in(client, cast.office)
    client.post(url, {**data, "approval_policy": str(two_step.pk), "auto_issue": "on", "name": "Bonafide letter"})
    stype.refresh_from_db()
    assert stype.name == "Bonafide letter" and stype.approval_policy != two_step and not stype.auto_issue
    sign_in(client, cast.dean)
    client.post(url, {**data, "approval_policy": str(two_step.pk), "name": "Renamed by the Dean"})
    stype.refresh_from_db()
    assert stype.approval_policy == two_step and stype.name == "Bonafide letter"


def test_letter_templates_are_written_by_office_staff_and_issued_documents_withdrawn_only_by_them(world, types, client):
    cast = world.cast
    template = DocumentTemplate.objects.get(key="bonafide")
    for person, status in ((cast.office, 200), (cast.dean, 403), (cast.admin, 403), (cast.student.user, 403)):
        sign_in(client, person)
        assert client.get(reverse("services:template", args=[template.pk])).status_code == status, person
    request = desk.submit_request(cast.student, types["bonafide"], "Passport application", {}, cast.student.user)
    approvals.decide(cast.office, request, "approve")
    document = IssuedDocument.objects.get(request=request)
    refused(lambda person: desk.revoke(document, "Wrong date of birth", person), {"dean": cast.dean, "admin": cast.admin, "student": cast.student.user})
    with pytest.raises(desk.DeskProblem):
        desk.revoke(document, "  ", cast.office)  # a reason is needed
    desk.revoke(document, "Wrong date of birth", cast.office)
    assert "wrong date of birth" not in client.get(f"/verify/{document.verify_token}/").content.decode()  # the reason never goes public


# --- fees and waivers ------------------------------------------------------------------------------------------

@pytest.fixture
def fee(world):
    schedule = FeeSchedule.objects.create(fee_head=FeeHead.objects.create(name="Programme fee", kind="programme"), label="Semester III fee",
                                          programme=world.structure["programme"], batch=world.structure["batch"], term=world.structure["term"],
                                          amount=Decimal("50000"), due_on=timezone.localdate() + datetime.timedelta(days=10))
    fees.publish(schedule, notify_students=False)
    return schedule


def record_of(fee, student):
    return FeeRecord.objects.get(schedule=fee, student=student)


def test_a_fee_is_marked_paid_by_office_staff_only_with_a_proof_or_a_reason(world, fee):
    cast, record = world.cast, record_of(fee, world.cast.student)
    with pytest.raises(fees.FeeProblem):
        fees.verify(record, cast.office)  # no receipt and no reason
    refused(lambda person: fees.verify(record, person, "Seen on the statement"), {"dean": cast.dean, "admin": cast.admin, "teacher": cast.instructor.user,
                                                                                "ended office staff": world.people["ended_office_staff"].user})
    fees.verify(record, cast.office, "Seen on the University statement of 3 September")
    event = AuditEvent.objects.get(object_type="fees.FeeRecord", object_id=str(record.pk), action="approve")
    assert event.changes["before"]["status"] == "pending" and event.changes["after"]["status"] == "verified" and event.changes["after"]["proof"] == "written reason"


def test_a_fee_waiver_is_asked_by_office_staff_and_decided_by_the_dean_never_by_the_asker(world, fee):
    cast, record = world.cast, record_of(fee, world.cast.student)
    refused(lambda person: waivers.request_waiver(record, person, "Hardship"), {"dean": cast.dean, "admin": cast.admin, "student": cast.student.user})
    waiver = waivers.request_waiver(record, cast.office, "Family hardship; the scholarship was delayed")
    both = world.make_user("both@test.example", "office_staff", "dean")
    clerk = world.make_user("clerk2@test.example", "office_staff")
    refused(lambda person: waivers.decide(waiver, person, "approve"), {"the asker": cast.office, "another clerk": clerk, "admin": cast.admin})
    assert approvals.can_act(both, waiver) is True  # holds the Dean's role and did not ask: allowed
    assert waivers.decide(waiver, cast.dean, "approve") == "approved"
    record.refresh_from_db()
    assert record.status == "waived" and record.verified_by == cast.dean
    assert AuditEvent.objects.get(object_type="fees.FeeRecord", object_id=str(record.pk), action="approve").changes["after"]["asked_by"] == cast.office.full_name


def test_the_person_who_asked_for_a_waiver_cannot_decide_it_even_holding_the_deans_role(world, fee):
    both = world.make_user("both@test.example", "office_staff", "dean")
    waiver = waivers.request_waiver(record_of(fee, world.cast.student), both, "Hardship")
    assert approvals.can_act(both, waiver) is False
    with pytest.raises(PermissionDenied):
        waivers.decide(waiver, both, "approve")


def test_fee_schedules_are_written_by_office_staff_and_read_by_the_dean(world, fee, client):
    cast = world.cast
    refused(lambda person: fees.publish(fee, person), {"dean": cast.dean, "admin": cast.admin, "teacher": cast.instructor.user})
    sign_in(client, cast.dean)
    assert client.get(reverse("fees:office")).status_code == 200 and client.get(reverse("fees:schedule_new")).status_code == 403
    sign_in(client, cast.office)
    assert client.get(reverse("fees:schedule_new")).status_code == 200


def test_a_student_pays_and_reads_only_their_own_fee_records(world, fee, client):
    cast, record = world.cast, record_of(fee, world.cast.student)
    sign_in(client, cast.student2.user)
    assert client.post(reverse("fees:pay", args=[record.pk]), {"amount": "50000", "paid_on": timezone.localdate().isoformat(), "txn_ref": "DU1"}).status_code == 404
    assert record.pk.hex not in client.get(reverse("fees:mine")).content.decode().replace("-", "")
    sign_in(client, cast.student.user)
    assert client.get(reverse("fees:mine")).status_code == 200


# --- placements ------------------------------------------------------------------------------------------------

def test_placement_figures_are_drafted_by_office_staff_and_published_by_someone_else(world):
    cast = world.cast
    season = PlacementSeason(programme=world.structure["programme"], label="2025-26", eligible=40, placed=38, median_ctc=Decimal("12.5"),
                             average_ctc=Decimal("13.0"), highest_ctc=Decimal("20.0"))
    refused(lambda person: placements.save_season(PlacementSeason(programme=season.programme, label="x", eligible=1, placed=1), person, "", ""),
            {"dean": cast.dean, "admin": cast.admin, "teacher": cast.instructor.user, "ended office staff": world.people["ended_office_staff"].user})
    draft = placements.save_season(season, cast.office, "Consulting 50\nAnalytics 50", "Acme Analytics")
    refused(lambda person: placements.publish(draft, person), {"the drafter": cast.office, "admin": cast.admin, "teacher": cast.instructor.user})
    clerk = world.make_user("clerk2@test.example", "office_staff")
    placements.publish(draft, clerk)
    assert PlacementSeason.objects.get(pk=draft.pk).published
    placements.unpublish(draft, cast.dean)  # the Dean may withdraw and publish: they never draft
    placements.publish(draft, cast.dean)
    assert PlacementSeason.objects.get(pk=draft.pk).approved_by == cast.dean


# --- directory records and reports -----------------------------------------------------------------------------

def test_directory_records_are_written_by_office_staff_read_by_the_dean_and_a_linked_email_stays(world, client):
    cast, person = world.cast, Faculty.objects.get(pk=world.faculty.pk)
    person.email = "meera@fcb.example"
    person.save()
    url = reverse("people:faculty_edit", args=[person.pk])
    data = {"title": "Dr.", "full_name": "Meera T. Test", "designation": person.designation, "sort_order": 100, "is_public": "on", "email": "other@example.org"}
    sign_in(client, cast.dean)
    assert client.get(url).status_code == 200 and client.post(url, data).status_code == 403
    for who in (cast.admin, cast.instructor.user, cast.coordinator, cast.student.user):
        sign_in(client, who)
        assert client.get(url).status_code == 403, who
    sign_in(client, cast.office)
    assert client.post(url, data).status_code == 302
    person.refresh_from_db()
    assert person.full_name == "Meera T. Test" and person.email == "meera@fcb.example"  # a record linked to an account keeps its email
    clerk = Staff.objects.create(full_name="Clerk Test", designation="Clerk")
    assert client.post(reverse("people:staff_edit", args=[clerk.pk]), {"full_name": "Clerk T", "designation": "Clerk", "employment": "regular", "sort_order": 100}).status_code == 302
    sign_in(client, cast.dean)
    assert client.post(reverse("people:staff_edit", args=[clerk.pk]), {"full_name": "Hacked", "designation": "Clerk", "employment": "regular", "sort_order": 100}).status_code == 403


def test_a_teacher_edits_only_their_own_public_profile(world, client):
    cast = world.cast
    sign_in(client, cast.instructor.user)
    assert client.post(reverse("people:my_profile"), {"bio": "I teach analytics.", "orcid": "0000-0001"}).status_code == 302
    assert Faculty.objects.get(pk=world.faculty.pk).bio == "I teach analytics."
    assert Faculty.objects.exclude(pk=world.faculty.pk).filter(bio="I teach analytics.").count() == 0
    for person in (cast.student.user, cast.office, cast.dean, cast.admin):
        sign_in(client, person)
        assert client.get(reverse("people:my_profile")).status_code == 403, person


def test_reports_are_limited_to_the_coordinators_programme_and_the_dean_alone_sees_programmes_at_a_glance(world, client):
    cast = world.cast
    sign_in(client, cast.coordinator, "faculty")
    shown = [row["programme"].short_name for row in client.get(reverse("analytics:my_programmes")).context["rows"]]
    assert shown == ["MBA (BA)"]  # the coordinator's own programme and no other
    assert client.get(reverse("analytics:dashboard")).status_code == 403
    sign_in(client, cast.office)
    assert client.get(reverse("analytics:dashboard")).status_code == 200 and client.get(reverse("analytics:programmes")).status_code == 403
    sign_in(client, cast.dean)
    assert client.get(reverse("analytics:programmes")).status_code == 200
    for person in (cast.admin, cast.instructor.user, cast.student.user, cast.ended_coordinator):
        sign_in(client, person)
        assert client.get(reverse("analytics:dashboard")).status_code == 403, person
