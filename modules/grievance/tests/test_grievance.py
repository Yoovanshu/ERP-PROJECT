"""Grievance rules: public tickets with codes, who sees what, anonymity, replies, due dates and the
Dean's overdue alert. Ethics: applying, deciding, and the clearance letter for students."""
import datetime

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent, Notification
from modules.grievance import services
from modules.grievance.models import EthicsApplication, Grievance

TEXT = "The water cooler on the second floor has not worked for four days now."


@pytest.fixture
def committee(make_user):
    return make_user("committee@test.example", "faculty", "grievance_committee", first_name="Committee")


def test_public_ticket_can_be_followed_with_its_code(client, db, committee):
    response = client.post(reverse("grievance:public"), {"category": "infrastructure", "subject": "Water cooler", "description": TEXT,
                                                         "name": "Rekha", "email": "rekha@example.com"})
    assert response.status_code == 302 and response["Location"] == reverse("grievance:received")
    item = Grievance.objects.get()
    assert item.ticket_no.startswith("GR-") and item.submitted_by is None
    assert item.due_on > timezone.localdate()
    assert Notification.objects.filter(user=committee, kind="grievance").exists()
    page = client.get(reverse("grievance:received")).content.decode()
    assert item.ticket_no in page
    code = page.split('class="stub__code">')[1].split("<")[0]  # the code is stored only as a hash: the receipt page is the one place it is shown
    assert len(code) == 10 and code not in item.access_code

    stranger = client.__class__()
    wrong = stranger.post(reverse("grievance:track"), {"action": "find", "ticket": item.ticket_no, "code": "000000"})
    assert "No grievance matches" in wrong.content.decode()
    stranger.post(reverse("grievance:track"), {"action": "find", "ticket": item.ticket_no.lower(), "code": code.lower()})
    assert "Water cooler" in stranger.get(reverse("grievance:track")).content.decode()
    stranger.post(reverse("grievance:track"), {"action": "reply", "body": "It is still not fixed."})
    message = item.messages.get()
    assert message.author is None and message.from_person


def test_spam_trap_and_short_text(client, db):
    client.post(reverse("grievance:public"), {"category": "other", "subject": "Buy now", "description": TEXT, "anonymous": "on", "website": "x"})
    assert not Grievance.objects.exists()
    with pytest.raises(services.GrievanceProblem):
        services.submit("other", "Hi", "Too short")


def test_conduct_complaints_stay_with_the_committee(db, student, office, committee):
    item = services.submit("conduct", "Pressure to pay for a party", TEXT, user=student.user, anonymous=True)
    assert services.can_see(committee, item) and item.submitted_by is None  # an anonymous grievance stores no account; the code tracks it
    assert not services.can_see(office, item)
    assert item not in services.visible_to(office) and item in services.visible_to(committee)
    assert item.name == "" and item.contact_email == ""
    event = AuditEvent.objects.get(object_id=str(item.pk))
    assert event.actor is None and event.ip is None


def test_anonymous_messages_carry_no_name_and_notes_stay_internal(db, student, committee, client):
    item = services.submit("academic", "Marks not shown", TEXT, user=student.user, anonymous=True)
    mine = services.reply(item, "One more detail.", None)  # the person follows it with the access code
    assert mine.author is None
    note = services.reply(item, "Checked with the teacher.", committee, internal=True)
    assert note.internal and Grievance.objects.get(pk=item.pk).status == "open"  # a note does not count as an answer
    services.reply(item, "Marks are being entered this week.", committee)
    assert Grievance.objects.get(pk=item.pk).status == "in_progress"
    # the person does not see the internal note on the tracking page
    client.post(reverse("grievance:track"), {"action": "find", "ticket": item.ticket_no, "code": item.plain_access_code})
    page = client.get(reverse("grievance:track")).content.decode()
    assert "Checked with the teacher" not in page and "Marks are being entered" in page


def test_a_named_ticket_reaches_the_person_in_their_inbox(db, student, committee):
    item = services.submit("academic", "Marks not shown", TEXT, user=student.user)
    assert item.submitted_by == student.user
    services.reply(item, "Marks are being entered this week.", committee)
    assert Notification.objects.filter(user=student.user, title__startswith="Reply on").count() == 1


def test_resolve_reopen_close_and_email_for_people_without_accounts(db, committee):
    item = services.submit("administrative", "Receipt missing", TEXT, name="Sunil", email="sunil@example.com")
    with pytest.raises(services.GrievanceProblem):
        services.resolve(item, committee, "  ")
    services.resolve(item, committee, "The receipt was sent again.")
    assert mail.outbox and item.plain_access_code not in mail.outbox[-1].body
    services.reopen(item, "It never arrived.")
    assert item.status == "in_progress" and item.resolved_at is None
    services.resolve(item, committee, "Sent to your other email address.")
    services.close(item, committee)
    with pytest.raises(services.GrievanceProblem):
        services.reply(item, "Hello?")


def test_overdue_tickets_reach_the_dean_once(db, make_user):
    dean = make_user("dean@test.example", "dean")
    item = services.submit("infrastructure", "Broken chairs", TEXT, name="A visitor")
    Grievance.objects.filter(pk=item.pk).update(due_on=timezone.localdate() - datetime.timedelta(days=1))
    assert services.escalate_overdue() == 1
    assert services.escalate_overdue() == 0
    assert Notification.objects.filter(user=dean, title__startswith="Overdue").count() == 1


def test_working_days_skip_weekends():
    friday = datetime.date(2026, 10, 2)
    assert services.working_days_after(friday, 1) == datetime.date(2026, 10, 5)
    assert services.working_days_after(friday, 7) == datetime.date(2026, 10, 13)


def test_ethics_application_flow(db, student, faculty, make_user):
    reviewer = make_user("ethics@test.example", "faculty", "ethics_committee")
    dean = make_user("dean@test.example", "dean")
    app = services.apply_for_ethics(student.user, "Trust in UPI payments", "Interviews with thirty shopkeepers about why they use or avoid UPI.",
                                    True, "Recorded and typed up.", supervisor=faculty)
    assert services.can_see_application(faculty.user, app) and services.can_see_application(reviewer, app) and services.can_see_application(dean, app)
    with pytest.raises(services.GrievanceProblem):
        services.decide_ethics(app, reviewer, "returned")  # needs a note
    services.decide_ethics(app, reviewer, "returned", "Add a consent form in Hindi.")
    services.resubmit(app, student.user, app.summary, "Recorded, typed up, then deleted.")
    assert EthicsApplication.objects.get(pk=app.pk).status == "submitted"
    services.decide_ethics(app, reviewer, "in_review")
    services.decide_ethics(app, dean, "approved")
    with pytest.raises(services.GrievanceProblem):
        services.decide_ethics(app, dean, "rejected", "Too late")


def test_clearance_letter_for_students(db, student, make_user, django_capture_on_commit_callbacks):
    from modules.services.models import DocumentTemplate, IssuedDocument
    from modules.services.seed import ETHICS

    DocumentTemplate.objects.create(key="ethics-clearance", name="Research ethics clearance", html=ETHICS)
    reviewer = make_user("ethics2@test.example", "ethics_committee")
    dean = make_user("dean@test.example", "dean")
    app = services.apply_for_ethics(student.user, "Saving habits of gig workers", "A survey of delivery workers in Delhi about how they save for old age.",
                                    True, "Paper surveys without names.")
    services.decide_ethics(app, reviewer, "in_review")
    with django_capture_on_commit_callbacks(execute=True):
        services.decide_ethics(app, dean, "approved", "Cleared.")
    doc = IssuedDocument.objects.get(student=student)
    assert doc.serial_no.startswith("FCB/ETH/") and doc.file_id and doc.request_id is None
