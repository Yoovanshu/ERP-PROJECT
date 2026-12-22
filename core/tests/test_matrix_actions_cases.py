"""The permission matrix, action by action: restricted data, grievances, research ethics and the PhD.

Each test is named after the matrix row it checks. The right person succeeds, and each kind of wrong person is refused by the real service
or view, and what must be written to the audit log is checked there.
"""
import datetime

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent, Notification
from modules.grievance import services as grievance
from modules.grievance.models import EthicsApplication, Grievance
from modules.phd import awards, services as phd
from modules.phd.models import Milestone, PhDAward, PhDScholar, Supervision
from modules.profiles import restricted
from modules.profiles.forms import FieldForm
from modules.profiles.models import FormField, FormSchema, FormSection, FormResponse

from .matrix_world import sign_in
from .test_matrix_actions_teaching import refused

TEXT = "The water cooler on the second floor has not worked for four days now."
STUDY = "Interviews with thirty shopkeepers about why they use or avoid UPI payments."
REASON = "Checking the category certificate for a scholarship form"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


# --- restricted fields ------------------------------------------------------------------------------------------

@pytest.fixture
def profile(world):
    """A published form with a plain and two restricted questions, and the student's verified answers."""
    schema = FormSchema.objects.create(name="MBA profile", lineage="mba-profile", status="published", published_at=timezone.now())
    schema.audience_types.add("MBA")
    section = FormSection.objects.create(schema=schema, title="About you", order=1)
    fields = {key: FormField.objects.create(section=section, key=key, label=key.title(), purpose="Identity checks", restricted=hidden, order=n)
              for n, (key, hidden) in enumerate([("blood_group", False), ("aadhaar", True), ("category", True)], start=1)}
    response = FormResponse.objects.create(student=world.cast.student, schema=schema, status="verified", data={"blood_group": "B+"})
    response.set_restricted({"aadhaar": "1234 5678 9012", "category": "OBC"})
    response.save()
    return {"schema": schema, "section": section, "fields": fields, "response": response}


def test_restricted_fields_are_opened_only_by_office_staff_with_a_reason_and_each_look_is_audited(world, profile):
    cast, response = world.cast, profile["response"]
    refused(lambda person: restricted.reveal(response, person, REASON),
            {"dean": cast.dean, "admin": cast.admin, "teacher": cast.instructor.user, "coordinator": cast.coordinator, "student": cast.student.user})
    with pytest.raises(restricted.RestrictedProblem):
        restricted.reveal(response, cast.office, "short")
    assert not AuditEvent.objects.filter(action="view_restricted").exists()
    fields, answers = restricted.reveal(response, cast.office, REASON)
    assert answers["aadhaar"] == "1234 5678 9012" and {f.key for f in fields} == {"aadhaar", "category"}
    event = AuditEvent.objects.get(action="view_restricted")
    assert event.actor == cast.office and event.changes["reason"] == REASON
    assert "1234 5678 9012" not in f"{event.summary} {event.changes}"  # the reason and the questions are kept, never the answers


def test_a_restricted_export_is_made_by_office_staff_with_a_reason_and_tells_the_dean(world, profile):
    cast = world.cast
    args = (profile["schema"], ["blood_group", "aadhaar"], [profile["response"]])
    refused(lambda person: restricted.export_with_restricted(person, *args, REASON), {"dean": cast.dean, "admin": cast.admin, "teacher": cast.instructor.user})
    header, rows = restricted.export_with_restricted(cast.office, *args, REASON)
    assert len(rows) == 1
    note = Notification.objects.get(user=cast.dean, title="Restricted student data was exported")
    assert cast.office.full_name in note.body
    event = AuditEvent.objects.get(action="export")
    assert event.changes["count"] == 1 and "1234 5678 9012" not in str(event.changes)
    assert not Notification.objects.filter(user=cast.office, title="Restricted student data was exported").exists()


def test_a_form_designer_cannot_unrestrict_a_question_that_already_has_answers(world, profile):
    field = profile["fields"]["aadhaar"]
    data = {"section": str(profile["section"].pk), "label": "Aadhaar number", "key": "aadhaar", "field_type": "text", "purpose": "Identity checks", "lock_after_verify": "on"}
    editor = FieldForm(data, instance=field, schema=profile["schema"])
    assert not editor.is_valid() and "already answered" in editor.errors["restricted"][0]


# --- grievances ------------------------------------------------------------------------------------------------

def ticket(item):
    return reverse("grievance:ticket", args=[item.pk])


def test_conduct_grievances_are_read_by_the_committee_and_the_dean_and_never_by_the_office(world, client):
    cast, committee = world.cast, world.people["grievance_committee"].user
    item = grievance.submit("conduct", "Pressure to pay for a party", TEXT, user=cast.student.user)
    for person in (committee, cast.dean, cast.student.user):
        sign_in(client, person)
        assert client.get(ticket(item)).status_code == 200, person
    for person in (cast.office, cast.admin, cast.instructor.user, cast.coordinator, world.people["ended_grievance_committee"].user):
        sign_in(client, person)
        assert client.get(ticket(item)).status_code == 403, person
    refused(lambda person: grievance.route(item, committee, person), {"office": cast.office, "admin": cast.admin})
    refused(lambda person: grievance.reply(item, "We are on it", person), {"office": cast.office, "admin": cast.admin, "dean": cast.dean})


def test_general_grievances_are_routed_by_office_staff_and_answered_by_the_committee(world, client):
    cast, committee = world.cast, world.people["grievance_committee"].user
    item = grievance.submit("infrastructure", "Water cooler", TEXT, user=cast.student.user)
    sign_in(client, cast.office)
    assert client.get(ticket(item)).status_code == 200  # office staff read a general grievance
    refused(lambda person: grievance.resolve(item, person, "Done"), {"office": cast.office, "admin": cast.admin, "teacher": cast.instructor.user})
    grievance.route(item, committee, cast.office)
    grievance.reply(item, "We are on it.", committee)
    grievance.resolve(item, committee, "The cooler was repaired.")
    assert Grievance.objects.get(pk=item.pk).status == "resolved"


def test_an_anonymous_grievance_stores_no_submitter_and_leaves_no_trace_in_the_audit(world, client):
    cast = world.cast
    sign_in(client, cast.student.user)
    client.post(reverse("grievance:new"), {"category": "academic", "subject": "Marks not shown", "description": TEXT, "anonymous": "on"})
    item = Grievance.objects.get()
    assert item.submitted_by is None and item.is_anonymous and item.name == "" and item.contact_email == ""
    event = AuditEvent.objects.get(object_type="grievance.Grievance", object_id=str(item.pk), action="create")
    assert event.actor is None and event.ip is None
    assert cast.student.user.grievances.count() == 0


# --- research ethics ------------------------------------------------------------------------------------------

def test_an_ethics_application_is_reviewed_by_the_committee_decided_by_the_dean_and_office_staff_have_no_part(world, client):
    cast, committee = world.cast, world.people["ethics_committee"].user
    app = grievance.apply_for_ethics(cast.student.user, "Trust in UPI payments", STUDY, True, "Recorded and typed up.", supervisor=world.faculty)
    refused(lambda person: grievance.decide_ethics(app, person, "in_review"), {"office": cast.office, "admin": cast.admin, "dean": cast.dean, "teacher": cast.instructor.user,
                                                                             "ended member": world.people["ended_ethics_committee"].user})
    grievance.decide_ethics(app, committee, "in_review")
    refused(lambda person: grievance.decide_ethics(app, person, "approved", "Cleared."),
            {"committee": committee, "office": cast.office, "admin": cast.admin, "supervisor": cast.instructor.user})
    for person in (cast.office, cast.admin):
        sign_in(client, person)
        assert client.get(reverse("grievance:ethics_detail", args=[app.pk])).status_code == 403, person
    grievance.decide_ethics(app, cast.dean, "approved", "Cleared.")
    assert EthicsApplication.objects.get(pk=app.pk).decided_by == cast.dean


# --- the PhD ---------------------------------------------------------------------------------------------------

@pytest.fixture
def scholar(world):
    item = PhDScholar.objects.create(student=world.cast.student, stage="research", research_area="Finance", tentative_title="Saving among gig workers")
    Supervision.objects.create(scholar=item, faculty=world.faculty, role="supervisor")
    return item


def submitted_report(scholar):
    report = Milestone.objects.create(scholar=scholar, kind="progress_report", due_on=timezone.localdate() + datetime.timedelta(days=3))
    return phd.submit_report(report, scholar.student.user, SimpleUploadedFile("report.pdf", PDF, content_type="application/pdf"))


def test_a_progress_report_is_signed_off_only_by_the_scholars_supervisors_and_the_phd_coordinator(world, scholar):
    cast, coordinator = world.cast, world.people["phd_coordinator"].user
    report = submitted_report(scholar)
    refused(lambda person: phd.sign_off(report, person), {"office": cast.office, "dean": cast.dean, "admin": cast.admin, "other teacher": cast.other_teacher.user,
                                                          "ended coordinator": world.people["ended_phd_coordinator"].user})
    phd.sign_off(report, coordinator, "Fine")
    assert Milestone.objects.get(pk=report.pk).status == "completed"
    assert phd.sign_off(submitted_report(scholar), cast.instructor.user, "Good").supervisor_signed_off


def test_office_staff_read_a_scholars_status_but_never_the_report_or_the_notes(world, scholar, client):
    submitted_report(scholar)
    sign_in(client, world.cast.office)
    page = client.get(reverse("phd:scholar", args=[scholar.pk])).content.decode()
    assert "Saving among gig workers" in page and "/files/" not in page
    assert phd.can_see_status(world.cast.office, scholar) and not phd.can_view(world.cast.office, scholar)


@pytest.fixture
def viva(scholar):
    yesterday = timezone.now() - datetime.timedelta(days=1)
    return Milestone.objects.create(scholar=scholar, kind="viva", status="scheduled", scheduled_at=yesterday, due_on=yesterday.date(), venue_name="Conference Room")


def test_a_phd_is_awarded_by_two_people_the_coordinator_records_and_the_dean_approves(world, scholar, viva):
    cast, coordinator = world.cast, world.people["phd_coordinator"].user
    refused(lambda person: awards.record_viva(viva, person), {"office": cast.office, "dean": cast.dean, "admin": cast.admin, "supervisor": cast.instructor.user})
    award = awards.record_viva(viva, coordinator, "Recommended for award")
    assert PhDScholar.objects.get(pk=scholar.pk).stage == "research"  # recording alone awards nothing
    refused(lambda person: awards.decide(award, person, "approve"),
            {"the coordinator who recorded it": coordinator, "office": cast.office, "admin": cast.admin, "supervisor": cast.instructor.user, "scholar": cast.student.user})
    assert awards.decide(award, cast.dean, "approve") == "approved"
    assert PhDScholar.objects.get(pk=scholar.pk).stage == "awarded"
    assert PhDAward.objects.get(pk=award.pk).decided_by == cast.dean


def test_a_coordinator_cannot_record_the_viva_of_a_scholar_they_supervise(world, scholar, viva):
    cast = world.cast
    cast.instructor.user.role_assignments.create(role_id="phd_coordinator")
    cast.instructor.user.clear_role_cache()
    with pytest.raises(phd.PhDProblem):
        awards.record_viva(viva, cast.instructor.user)
    assert not PhDAward.objects.exists()


def test_the_phd_coordinator_schedules_and_office_staff_the_dean_and_the_admin_cannot(world, scholar):
    cast, coordinator = world.cast, world.people["phd_coordinator"].user
    when = timezone.now() + datetime.timedelta(days=5)
    refused(lambda person: phd.schedule(scholar, "rac", when, "Room", person), {"office": cast.office, "dean": cast.dean, "admin": cast.admin, "teacher": cast.instructor.user})
    assert phd.schedule(scholar, "rac", when, "Room", coordinator).status == "scheduled"
    # the scholar is sent to their own page, a supervisor to the scholar's page: each link opens for the person it was sent to
    links = {n.user_id: n.link for n in Notification.objects.filter(kind="phd", title__contains="scheduled")}
    assert links[cast.student.user.pk] == reverse("phd:mine") and links[cast.instructor.user.pk] == reverse("phd:scholar", args=[scholar.pk])
