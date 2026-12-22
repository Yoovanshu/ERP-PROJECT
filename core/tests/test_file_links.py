"""No dead links to private files: a page shows a link to a file only to someone who can open it, and plain words to everyone else.

`{% if file|can_open:request.user %}` asks `StoredFile.can_view`, the same question the `/files/<id>/` page asks. The pages checked here
are the ones where a viewer who may read the record may not open the file behind it (the Dean on fee receipts, leave letters and profile
files; office staff on doctoral reports).
"""
import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import StoredFile
from core.templatetags.core_tags import can_open
from modules.academics.tests.cast import make_cast

from .samples import PDF, picture, upload
from .test_file_access import _profile_file


@pytest.fixture
def cast(structure, faculty, student, make_user):
    return make_cast(make_user, structure, faculty, student)


def keep(student, name="a.pdf"):
    return StoredFile.from_upload(upload(name, PDF, "application/pdf"), owner=student.user)


def link(stored):
    return f"/files/{stored.pk}/"


def page(client, person, url_name, *args):
    client.force_login(person)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    response = client.get(reverse(url_name, args=args))
    assert response.status_code == 200, (person, url_name)
    return response.content.decode()


# --- the filter itself --------------------------------------------------------------------------------

def test_the_filter_answers_for_the_owner_a_stranger_and_nobody(cast, db):
    stored = keep(cast.student)
    assert can_open(stored, cast.student.user) is True and can_open(str(stored.pk), cast.student.user) is True
    assert can_open(stored, cast.outsider) is False and can_open(stored, cast.admin) is False
    assert can_open(None, cast.student.user) is False and can_open("", cast.student.user) is False
    assert can_open("not-an-id", cast.student.user) is False
    assert can_open("00000000-0000-0000-0000-000000000000", cast.student.user) is False
    anonymous = SimpleNamespace(is_authenticated=False)
    assert can_open(stored, anonymous) is False


def test_the_filter_asks_the_same_question_as_the_file_page(cast, client, db):
    stored = keep(cast.student)
    for person in (cast.student.user, cast.outsider, cast.office, cast.dean, cast.admin):
        person.clear_role_cache()
        client.force_login(person)
        status = client.get(reverse("core:stored_file", args=[stored.pk])).status_code
        assert (status == 200) is can_open(stored, person), person


# --- the Dean reads the record but not the file behind it ----------------------------------------------

def test_the_dean_sees_fee_receipts_as_words_and_office_staff_as_links(cast, client, structure):
    from modules.fees.models import FeeHead, FeeRecord, FeeSchedule

    stored = keep(cast.student)
    head = FeeHead.objects.create(name="Programme fee", kind="programme")
    schedule = FeeSchedule.objects.create(fee_head=head, label="Semester III", programme=structure["programme"], batch=structure["batch"],
                                          term=structure["term"], amount=Decimal("50000"), due_on=timezone.localdate())
    FeeRecord.objects.create(student=cast.student, schedule=schedule, receipt=stored, status="submitted")
    dean = page(client, cast.dean, "fees:schedule", schedule.pk)
    assert "Receipt kept by the office" in dean and link(stored) not in dean
    office = page(client, cast.office, "fees:schedule", schedule.pk)
    assert link(stored) in office and "kept by the office" not in office


def test_the_leave_letter_link_is_shown_to_the_coordinator_who_decides_and_to_nobody_who_cannot_open_it(cast, client):
    from core.seed import seed_policies
    from modules.attendance import services

    seed_policies()
    today = timezone.localdate()
    leave = services.submit_leave(cast.student, "medical", today, today, "Fever", upload=upload("note.pdf", PDF, "application/pdf"), user=cast.student.user)
    assert link(leave.evidence) in page(client, cast.coordinator, "attendance:leave_approvals")
    for person in (cast.dean, cast.office):  # they read the list of requests, not the letters
        assert link(leave.evidence) not in page(client, person, "attendance:leave_approvals")
    assert can_open(leave.evidence, cast.coordinator) and can_open(leave.evidence, cast.office) and not can_open(leave.evidence, cast.dean)


def test_the_dean_sees_profile_files_as_words_and_office_staff_as_links(cast, client):
    stored = _profile_file(client, SimpleNamespace(student=cast.student), "scan", "file", False, PDF, "scan.pdf", "application/pdf")
    from modules.profiles.models import FormResponse

    response = FormResponse.objects.get(student=cast.student)
    html = page(client, cast.dean, "profiles:review", response.pk)
    assert "File kept by the office" in html and link(stored) not in html
    html = page(client, cast.office, "profiles:review", response.pk)
    assert link(stored) in html and "File kept by the office" not in html


def test_office_staff_see_a_doctoral_report_as_words_and_the_supervisor_and_coordinator_as_links(cast, client, make_user):
    from modules.phd.models import Milestone, PhDScholar, Supervision

    scholar = PhDScholar.objects.create(student=cast.student, stage="research")
    Supervision.objects.create(scholar=scholar, faculty=cast.instructor, role="supervisor")
    stored = StoredFile.from_upload(upload("report.pdf", PDF, "application/pdf"), owner=cast.student.user, restricted=True)
    Milestone.objects.create(scholar=scholar, kind="progress_report", document=stored, status="submitted", due_on=datetime.date.today())
    html = page(client, cast.office, "phd:scholar", scholar.pk)
    assert "File kept by the supervisors" in html and link(stored) not in html
    coordinator = make_user("phdc@test.example", "faculty", "phd_coordinator")
    for person in (cast.instructor.user, coordinator):
        assert link(stored) in page(client, person, "phd:scholar", scholar.pk)


def test_the_committee_and_the_dean_get_grievance_and_ethics_links_and_the_office_gets_the_general_one(cast, client, make_user):
    from modules.grievance import services

    committee = make_user("gc@test.example", "faculty", "grievance_committee")
    general = services.submit("academic", "Marks", "The marks for the class test were added up wrongly in the sheet.", user=cast.student.user,
                              upload=upload("note.pdf", PDF, "application/pdf"))
    conduct = services.submit("conduct", "Pressure", "Someone is pressing students to pay for a party they do not want.", user=cast.student.user,
                              upload=upload("note.pdf", PDF, "application/pdf"))
    for person in (committee, cast.dean, cast.office):
        assert link(general.attachment) in page(client, person, "grievance:ticket", general.pk)
    for person in (committee, cast.dean):
        assert link(conduct.attachment) in page(client, person, "grievance:ticket", conduct.pk)
    ethics = make_user("ec@test.example", "faculty", "ethics_committee")
    app = services.apply_for_ethics(cast.student.user, "Saving among gig workers", "A survey of how gig workers save, with interviews. " * 2, True,
                                    "Interviews stored on an encrypted drive.", supervisor=cast.instructor, uploads=[upload("study.pdf", PDF, "application/pdf")])
    document = app.documents.get()
    for person in (ethics, cast.dean, cast.student.user, cast.instructor.user):
        assert link(document) in page(client, person, "grievance:ethics_detail", app.pk)


def test_the_register_draws_a_photo_only_for_someone_who_can_open_it(cast, db):
    from modules.attendance.views import _photo_url

    stored = StoredFile.from_upload(upload("me.png", picture("PNG"), "image/png"), owner=cast.student.user)
    cast.student.photo = stored
    cast.student.save(update_fields=["photo"])
    for person in (cast.instructor.user, cast.coordinator, cast.office):
        assert _photo_url(cast.student, person) == link(stored)
    for person in (cast.other_teacher.user, cast.other_coordinator, cast.dean, cast.admin):
        assert _photo_url(cast.student, person) == ""
