"""Who may open which private file, and the audit row every open by someone else leaves behind.

There is no blanket rule: the office, the Dean and the super admin open only what a module's rule gives them. For each kind of file
the right people open it (one audit row each), everyone else is refused (and nothing is recorded), and an ended role gives nothing.
"""
import datetime
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from core import file_access, files
from core.models import AuditEvent, RoleAssignment, StoredFile, User
from core.services import end_role

from .samples import PDF, picture, upload

KINDS = ["fee proof", "issued document", "profile document", "profile photo", "leave evidence", "event photo", "phd report",
         "general grievance", "conduct grievance", "ethics document"]


def keep(student, restricted=False, data=PDF, name="a.pdf"):
    return StoredFile.from_upload(upload(name, data), owner=student.user, restricted=restricted)


def open_file(client, user, stored):
    """Open the file the way a browser does. Returns the status code."""
    client.force_login(user)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    response = client.get(reverse("core:stored_file", args=[stored.pk]))
    if response.streaming:
        b"".join(response.streaming_content)  # reading it all closes the file; a second response.close() would also close the database connection
    return response.status_code


def rows_for(stored):
    return AuditEvent.objects.filter(object_type="core.StoredFile", object_id=str(stored.pk)).order_by("id")


class World:
    """Everyone who might try to open a file."""

    def __init__(self, make_user, student, faculty, office, structure):
        self.structure, self.student, self.faculty, self.office = structure, student, faculty, office
        self.other_student = make_user("other@test.example", "student")
        self.dean = make_user("dean@test.example", "dean")
        self.admin = User.objects.create_superuser(email="root@test.example", password="fcb-test-2026", first_name="Root")
        self.admin_role = make_user("platform@test.example", "super_admin")
        self.other_faculty = make_user("faculty2@test.example", "faculty")
        from modules.people.models import Faculty

        Faculty.objects.create(user=self.other_faculty, full_name="Ravi Other", designation="professor", is_public=False)
        self.committee = make_user("committee@test.example", "grievance_committee")
        self.ethics = make_user("ethics@test.example", "ethics_committee")
        self.phd_coordinator = make_user("phdc@test.example", "phd_coordinator")
        self.mba_coordinator = make_user("pc1@test.example", "programme_coordinator", scope={"programme_coordinator": ("programme", structure["programme"].pk)})
        self.mcom_coordinator = make_user("pc2@test.example", "programme_coordinator", scope={"programme_coordinator": ("programme", structure["mcom"].pk)})
        self.make_user = make_user

    def ended(self, email, role, **kwargs):
        """Someone who held the role and no longer does."""
        user = self.make_user(email, role, **kwargs)
        end_role(RoleAssignment.objects.get(user=user, role_id=role))
        user.clear_role_cache()
        return user


@pytest.fixture
def world(make_user, student, faculty, office, structure):
    return World(make_user, student, faculty, office, structure)


def common_refusals(w):
    return [w.other_student, w.other_faculty, w.admin, w.admin_role]


# Each builder returns (the file, the people who may open it besides its owner, the people who may not).

def fee_proof(w):
    from modules.fees.models import FeeHead, FeeRecord, FeeSchedule

    stored = keep(w.student)
    head = FeeHead.objects.create(name="Programme fee", kind="programme")
    schedule = FeeSchedule.objects.create(fee_head=head, label="Semester III", programme=w.structure["programme"], batch=w.structure["batch"],
                                          term=w.structure["term"], amount=Decimal("50000"), due_on=timezone.localdate())
    FeeRecord.objects.create(student=w.student, schedule=schedule, receipt=stored, status="submitted")
    return stored, [w.office], [*common_refusals(w), w.dean, w.faculty.user, w.ended("o1@test.example", "office_staff")]


def issued_document(w):
    from modules.services.models import IssuedDocument

    stored = keep(w.student)
    IssuedDocument.objects.create(student=w.student, title="Bonafide", serial_no="FCB/T/1", file=stored, verify_token="tok1")
    return stored, [w.office, w.dean], [*common_refusals(w), w.faculty.user, w.ended("o2@test.example", "dean"), w.ended("o3@test.example", "office_staff")]


def _profile_file(client, w, key, field_type, restricted, data, name, mime):
    from modules.profiles.models import FormField, FormSchema, FormSection

    schema = FormSchema.objects.create(name="Test profile", lineage="test", status="published", published_at=w.student.created_at)
    schema.audience_types.add(w.student.student_type_id)
    section = FormSection.objects.create(schema=schema, title="Documents")
    FormField.objects.create(section=section, key=key, label=key.title(), field_type=field_type, restricted=restricted)
    client.force_login(w.student.user)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    response = client.post(reverse("profiles:answer"), {"key": key, "file": upload(name, data, mime)})
    assert response.status_code == 200 and b"Upload a" not in response.content
    return StoredFile.objects.get(owner=w.student.user)


def profile_document(w, client):
    stored = _profile_file(client, w, "proof", "file", True, PDF, "proof.pdf", "application/pdf")
    assert stored.restricted
    return stored, [w.office], [*common_refusals(w), w.dean, w.faculty.user, w.ended("o4@test.example", "office_staff")]


def profile_photo(w, client):
    stored = _profile_file(client, w, "photo", "photo", False, picture("PNG"), "me.png", "image/png")
    return stored, [w.office, w.faculty.user], [w.other_student, w.other_faculty, w.dean, w.admin, w.admin_role, w.ended("o5@test.example", "office_staff")]


def leave_evidence(w):
    from modules.attendance.models import LeaveRequest

    stored = keep(w.student)
    today = timezone.localdate()
    LeaveRequest.objects.create(ref_no="LV-1", student=w.student, kind="medical", from_date=today, to_date=today, reason="Unwell", evidence=stored)
    ended = w.ended("pc3@test.example", "programme_coordinator", scope={"programme_coordinator": ("programme", w.structure["programme"].pk)})
    return stored, [w.office, w.mba_coordinator], [*common_refusals(w), w.dean, w.mcom_coordinator, ended, w.faculty.user]


def event_photo(w, venue, aware):
    from modules.bookings.models import BookingRequest, EventReport, StudentBody

    stored = keep(w.student)
    body, other = StudentBody.objects.create(name="Finance Club", slug="fin"), StudentBody.objects.create(name="Drama Club", slug="drama")
    booking = BookingRequest.objects.create(ref_no="BK-1", requester=w.student.user, body=body, title="Talk", venue=venue,
                                            starts_at=aware(-3, "10:00"), ends_at=aware(-3, "12:00"))
    EventReport.objects.create(booking=booking, summary="Went well", submitted_by=w.student.user).photos.add(stored)
    advisor = w.make_user("fa1@test.example", "faculty_advisor", scope={"faculty_advisor": ("student_body", body.pk)})
    elsewhere = w.make_user("fa2@test.example", "faculty_advisor", scope={"faculty_advisor": ("student_body", other.pk)})
    ended = w.ended("fa3@test.example", "faculty_advisor", scope={"faculty_advisor": ("student_body", body.pk)})
    return stored, [w.office, advisor], [*common_refusals(w), w.dean, elsewhere, ended]


def phd_report(w):
    from modules.phd.models import Milestone, PhDScholar, Supervision

    scholar = PhDScholar.objects.create(student=w.student, stage="research")
    Supervision.objects.create(scholar=scholar, faculty=w.faculty, role="supervisor")
    stored = keep(w.student, restricted=True)
    Milestone.objects.create(scholar=scholar, kind="progress_report", document=stored, status="submitted")
    ended = w.ended("phd2@test.example", "phd_coordinator")
    return stored, [w.faculty.user, w.phd_coordinator], [*common_refusals(w), w.office, w.dean, ended]


def grievance_file(w, category):
    from modules.grievance import services

    item = services.submit(category, "Problem", "Something happened that the committee should know about.", user=w.student.user,
                           upload=upload("note.pdf", PDF, "application/pdf"))
    stored = item.attachment
    ended = w.ended("gc2@test.example", "grievance_committee")
    allowed = [w.committee, w.dean] + ([w.office] if category != "conduct" else [])
    refused = [*common_refusals(w), w.faculty.user, ended] + ([w.office] if category == "conduct" else [])
    return stored, allowed, refused


def ethics_document(w):
    from modules.grievance import services

    app = services.apply_for_ethics(w.student.user, "Saving among gig workers", "A survey of how gig workers save, with interviews. " * 2, True,
                                    "Interviews stored on an encrypted drive.", supervisor=w.faculty, uploads=[upload("study.pdf", PDF, "application/pdf")])
    ended = w.ended("ec2@test.example", "ethics_committee")
    return app.documents.get(), [w.ethics, w.dean, w.faculty.user], [*common_refusals(w), w.office, ended]


@pytest.fixture
def build(world, client, venue, aware):
    def _build(kind):
        return {"fee proof": lambda: fee_proof(world), "issued document": lambda: issued_document(world),
                "profile document": lambda: profile_document(world, client), "profile photo": lambda: profile_photo(world, client),
                "leave evidence": lambda: leave_evidence(world), "event photo": lambda: event_photo(world, venue, aware),
                "phd report": lambda: phd_report(world), "general grievance": lambda: grievance_file(world, "academic"),
                "conduct grievance": lambda: grievance_file(world, "conduct"), "ethics document": lambda: ethics_document(world)}[kind]()

    return _build


@pytest.mark.parametrize("kind", KINDS)
def test_the_right_people_open_it_and_each_open_by_someone_else_is_recorded(kind, build, client, world):
    stored, allowed, _ = build(kind)
    assert open_file(client, world.student.user, stored) == 200 and not rows_for(stored).exists()  # the owner: no row
    for number, person in enumerate(allowed, start=1):
        assert open_file(client, person, stored) == 200, f"{person.email} should open a {kind}"
        rows = rows_for(stored)
        assert rows.count() == number and rows.last().actor == person
        assert rows.last().action == ("view_restricted" if stored.restricted else "view_file")
        assert stored.can_view(person)


@pytest.mark.parametrize("kind", KINDS)
def test_everyone_else_is_refused_and_leaves_no_row(kind, build, client, world):
    stored, _, refused = build(kind)
    for person in refused:
        assert open_file(client, person, stored) == 403, f"{person.email} must not open a {kind}"
        assert not stored.can_view(person)
    assert not rows_for(stored).exists()


def test_the_audit_row_names_the_file_and_what_it_belongs_to_but_never_the_file_name(build, client, world):
    stored, _, _ = build("leave evidence")
    open_file(client, world.office, stored)
    row = rows_for(stored).get()
    assert row.summary == "Opened a private file of leave request LV-1" and row.object_id == str(stored.pk)
    assert row.changes["belongs_to"]["type"] == "attendance.LeaveRequest" and stored.original_name not in row.summary


def test_a_file_with_no_rule_opens_for_its_owner_alone_not_even_the_office(world, client):
    stored = keep(world.student)
    assert open_file(client, world.student.user, stored) == 200
    for person in (world.office, world.dean, world.admin, world.admin_role, world.committee):
        assert open_file(client, person, stored) == 403


def test_nobody_who_is_not_signed_in_opens_a_file(world, client):
    stored = keep(world.student)
    assert client.get(reverse("core:stored_file", args=[stored.pk])).status_code == 302


def test_an_account_that_was_switched_off_opens_nothing_not_even_its_own_file(world):
    stored = keep(world.student)
    world.student.user.is_active = False
    assert not stored.can_view(world.student.user)
    world.office.is_active = False
    assert not stored.can_view(world.office)


def test_a_file_whose_bytes_are_missing_from_the_disk_answers_a_plain_404_and_records_no_open(build, world, client, caplog):
    stored, openers, _ = build("fee proof")
    stored.file.storage.delete(stored.file.name)  # a restored database whose uploads were not restored: the row is there, the bytes are not
    with caplog.at_level("ERROR", logger="fcb.files"):
        status = open_file(client, openers[0], stored)
    assert status == 404
    assert not rows_for(stored).exists()  # nothing was opened, so nothing is written as opened
    assert [r.getMessage() for r in caplog.records if r.name == "fcb.files"] == [f"The private file {stored.pk} is missing from the disk (FileNotFoundError)"]


def test_a_conduct_grievance_file_stays_closed_to_the_office_even_with_every_other_role(build, world, client):
    stored, _, _ = build("conduct grievance")
    everything = world.make_user("everything@test.example", "office_staff", "faculty", "programme_coordinator", "phd_coordinator", "faculty_advisor",
                                 scope={"programme_coordinator": ("programme", world.structure["programme"].pk)})
    assert open_file(client, everything, stored) == 403


def test_an_anonymous_grievance_attachment_has_no_owner_but_the_committee_still_opens_it(world, client):
    from modules.grievance import services

    item = services.submit("conduct", "Problem", "Something happened that the committee should know about.", user=world.student.user,
                           anonymous=True, upload=upload("note.pdf", PDF, "application/pdf"))
    assert item.attachment.owner_id is None and item.attachment.restricted
    assert open_file(client, world.committee, item.attachment) == 200
    row = rows_for(item.attachment).get()
    assert row.actor == world.committee and world.student.user.email not in str(row.changes) + row.summary
    assert open_file(client, world.student.user, item.attachment) == 403  # nothing on the file points back to the person


def test_a_grievance_from_a_named_student_keeps_the_student_as_owner(world):
    from modules.grievance import services

    item = services.submit("academic", "Problem", "Something happened that the committee should know about.", user=world.student.user,
                           upload=upload("note.pdf", PDF, "application/pdf"))
    assert item.attachment.owner_id == world.student.user.id


def test_a_teachers_roster_photos_are_recorded_once_an_hour_not_on_every_page_load(build, client, world, monkeypatch):
    stored, _, _ = build("profile photo")
    for _ in range(3):
        assert open_file(client, world.faculty.user, stored) == 200
    assert rows_for(stored).filter(actor=world.faculty.user).count() == 1
    open_file(client, world.office, stored)  # a different person is a different row
    assert rows_for(stored).count() == 2
    monkeypatch.setattr("core.file_access.ROUTINE_WINDOW", datetime.timedelta(seconds=-1))  # "an hour later"
    open_file(client, world.faculty.user, stored)
    assert rows_for(stored).filter(actor=world.faculty.user).count() == 2


def test_a_rule_that_breaks_denies_instead_of_crashing(world):
    stored = keep(world.student)

    @files.access_rule
    def broken(user, stored_file):
        raise RuntimeError("bug")

    try:
        assert not stored.can_view(world.other_student)
    finally:
        file_access._rules.remove(broken)
