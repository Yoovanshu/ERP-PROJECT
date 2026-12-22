"""Doctoral rules: who sees a scholar, reports and sign-off, report cycles, reminders, public
seminars and vivas (with the automatic notice), and the journey."""
import datetime

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from core.models import Notification
from modules.phd import services
from modules.phd.models import Milestone, PhDScholar, Supervision

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


@pytest.fixture
def scholar(student, faculty):
    item = PhDScholar.objects.create(student=student, stage="research", research_area="Finance", tentative_title="Saving among gig workers")
    Supervision.objects.create(scholar=item, faculty=faculty, role="supervisor")
    return item


@pytest.fixture
def coordinator(make_user):
    return make_user("phdc@test.example", "faculty", "phd_coordinator", first_name="Priya")


def _pdf():
    return SimpleUploadedFile("report.pdf", PDF, content_type="application/pdf")


def test_report_goes_to_the_supervisor_and_back(scholar, student, faculty):
    report = Milestone.objects.create(scholar=scholar, kind="progress_report", due_on=timezone.localdate() + datetime.timedelta(days=5))
    with pytest.raises(services.PhDProblem):
        services.submit_report(report, faculty.user, _pdf())  # only the scholar submits
    services.submit_report(report, student.user, _pdf(), "Pilot survey done.")
    assert report.status == "submitted" and report.document.can_view(faculty.user)
    assert Notification.objects.filter(user=faculty.user, kind="phd").exists()
    with pytest.raises(services.PhDProblem):
        services.send_back(report, faculty.user, "")
    services.send_back(report, faculty.user, "Add the sampling plan.")
    assert report.status == "upcoming"
    services.submit_report(report, student.user, _pdf())
    services.sign_off(report, faculty.user, "Good progress.")
    assert report.status == "completed" and report.supervisor_signed_off and report.signed_off_at


def test_who_can_open_a_scholar(scholar, student, faculty, make_user, office):
    stranger = make_user("other@test.example", "faculty")
    coordinator = make_user("phdc@test.example", "faculty", "phd_coordinator")
    assert services.can_view(student.user, scholar) and services.can_view(faculty.user, scholar)
    assert services.can_view(coordinator, scholar) and not services.can_view(office, scholar)  # office staff read status, not the reports
    assert services.can_see_status(office, scholar) and not services.can_see_status(stranger, scholar)


def test_report_cycle_and_reminder(scholar, student, coordinator):
    due = timezone.localdate() + datetime.timedelta(days=10)
    with pytest.raises(services.PhDProblem):
        services.open_report_cycle(timezone.localdate(), coordinator)
    assert services.open_report_cycle(due, coordinator) == 1
    assert services.open_report_cycle(due, coordinator) == 0  # asked once only
    assert services.remind_due_reports() == 1
    assert services.remind_due_reports() == 0


def test_public_seminar_appears_on_the_website_with_a_notice(client, scholar, coordinator, django_capture_on_commit_callbacks):
    from modules.notices.models import Notice

    when = timezone.now() + datetime.timedelta(days=7)
    with django_capture_on_commit_callbacks(execute=True):
        seminar = services.schedule(scholar, "pre_submission", when, "Conference Room", coordinator)
    assert seminar.is_public and seminar.status == "scheduled"
    notice = Notice.objects.get(category="phd")
    assert notice.is_public and scholar.student.full_name in notice.title
    page = client.get(reverse("phd:public")).content.decode()
    assert "Saving among gig workers" in page
    ics = client.get(reverse("phd:calendar", args=[seminar.pk]))
    assert ics["Content-Type"].startswith("text/calendar") and b"BEGIN:VEVENT" in ics.content
    services.complete(seminar, coordinator, "Presented")
    assert PhDScholar.objects.get(pk=scholar.pk).stage == "research"  # a seminar does not change the stage


def test_private_meetings_stay_off_the_website(client, scholar, coordinator, django_capture_on_commit_callbacks):
    from modules.notices.models import Notice

    with django_capture_on_commit_callbacks(execute=True):
        services.schedule(scholar, "rac", timezone.now() + datetime.timedelta(days=3), "Committee Room", coordinator)
    assert not Notice.objects.exists()
    assert "Saving among gig workers" not in client.get(reverse("phd:public")).content.decode()


def test_journey_marks_where_the_scholar_is(scholar):
    today = timezone.localdate()
    Milestone.objects.create(scholar=scholar, kind="coursework", status="completed", due_on=today - datetime.timedelta(days=300))
    Milestone.objects.create(scholar=scholar, kind="proposal", status="completed", due_on=today - datetime.timedelta(days=200))
    Milestone.objects.create(scholar=scholar, kind="progress_report", status="upcoming", due_on=today + datetime.timedelta(days=30))
    states = {row["kind"]: row["state"] for row in services.journey(scholar)}
    assert states["coursework"] == "done" and states["proposal"] == "done"
    assert states["progress_report"] == "current" and states["viva"] == "todo" and "drc" not in states
