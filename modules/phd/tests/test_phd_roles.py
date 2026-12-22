"""Doctoral rules from the permission matrix: the PhD coordinator schedules and completes (not office staff), supervisors and the
coordinator sign off reports, and a degree is awarded by two people: the coordinator records the viva (never for a scholar they
supervise) and the Dean approves."""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core import approvals
from core.models import ApprovalPolicy, AuditEvent, Notification
from modules.phd import awards, services
from modules.phd.models import Milestone, PhDAward, PhDScholar, Supervision
from modules.phd.seed import seed_policy

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


@pytest.fixture
def scholar(student, faculty):
    item = PhDScholar.objects.create(student=student, stage="research", research_area="Finance", tentative_title="Saving among gig workers")
    Supervision.objects.create(scholar=item, faculty=faculty, role="supervisor")
    return item


@pytest.fixture
def coordinator(make_user):
    return make_user("phdc@test.example", "faculty", "phd_coordinator", first_name="Priya")


@pytest.fixture
def own_coordinator(faculty):
    """The scholar's own supervisor, who also holds the PhD coordinator role."""
    faculty.user.role_assignments.create(role_id="phd_coordinator")
    faculty.user.clear_role_cache()
    return faculty.user


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dara")


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin", first_name="Asha")


@pytest.fixture
def chain(roles):
    seed_policy()


@pytest.fixture
def viva(scholar):
    """A viva that was scheduled and has now taken place."""
    yesterday = timezone.now() - datetime.timedelta(days=1)
    return Milestone.objects.create(scholar=scholar, kind="viva", status="scheduled", scheduled_at=yesterday, due_on=yesterday.date(), venue_name="Conference Room")


def future():
    return timezone.now() + datetime.timedelta(days=5)


# --- scheduling and completing are the PhD coordinator's ---------------------------------------------------

def test_the_coordinator_schedules_and_completes_a_seminar(scholar, coordinator):
    seminar = services.schedule(scholar, "pre_submission", future(), "Committee Room", coordinator)
    assert seminar.status == "scheduled"
    services.complete(seminar, coordinator, "Presented well")
    seminar.refresh_from_db()
    assert seminar.status == "completed"
    event = AuditEvent.objects.filter(object_type="phd.Milestone", object_id=str(seminar.pk), summary__contains="held").get()
    assert event.changes["before"]["status"] == "scheduled" and event.changes["after"]["status"] == "completed"


def test_office_staff_the_dean_and_the_super_admin_cannot_schedule_complete_or_open_a_cycle(scholar, office, dean, admin, faculty):
    for person in (office, dean, admin, faculty.user):
        with pytest.raises(PermissionDenied):
            services.schedule(scholar, "rac", future(), "Room", person)
        with pytest.raises(PermissionDenied):
            services.open_report_cycle(timezone.localdate() + datetime.timedelta(days=9), person)
    seminar = Milestone.objects.create(scholar=scholar, kind="pre_submission", status="scheduled", scheduled_at=future())
    for person in (office, dean, admin):
        with pytest.raises(services.PhDProblem):  # a refusal is also a PhDProblem, so a form can show it
            services.complete(seminar, person)
    assert not Milestone.objects.filter(kind="rac").exists()


def test_the_pages_refuse_office_staff_who_try_to_schedule_complete_or_ask_for_reports(scholar, office, coordinator, client):
    seminar = Milestone.objects.create(scholar=scholar, kind="pre_submission", status="scheduled", scheduled_at=future())
    url = reverse("phd:scholar", args=[scholar.pk])
    client.force_login(office)
    assert client.get(url).status_code == 200 and client.get(reverse("phd:office")).status_code == 200  # status is readable
    day = (timezone.localdate() + datetime.timedelta(days=9)).isoformat()
    assert client.post(url, {"action": "schedule", "kind": "rac", "day": day, "time": "11:00", "venue": "Room"}).status_code == 403
    assert client.post(url, {"action": "complete", "milestone": str(seminar.pk)}).status_code == 403
    assert client.post(reverse("phd:office"), {"due_on": day}).status_code == 403
    seminar.refresh_from_db()
    assert seminar.status == "scheduled" and not Milestone.objects.filter(kind="rac").exists()
    client.force_login(coordinator)
    assert client.post(url, {"action": "schedule", "kind": "rac", "day": day, "time": "11:00", "venue": "Room"}).status_code == 302
    assert Milestone.objects.filter(kind="rac").exists()


def test_office_staff_read_status_but_not_the_reports_or_notes(scholar, student, office, client):
    report = Milestone.objects.create(scholar=scholar, kind="progress_report", due_on=timezone.localdate(), notes="Private note about the scholar")
    from django.core.files.uploadedfile import SimpleUploadedFile

    services.submit_report(report, student.user, SimpleUploadedFile("report.pdf", PDF, content_type="application/pdf"))
    client.force_login(office)
    page = client.get(reverse("phd:scholar", args=[scholar.pk])).content.decode()
    assert "Saving among gig workers" in page and "Private note" not in page and "/files/" not in page
    assert services.can_see_status(office, scholar) and not services.can_view(office, scholar)


def test_the_super_admin_opens_no_doctoral_page(scholar, admin, client):
    client.force_login(admin)
    for url in (reverse("phd:office"), reverse("phd:scholar", args=[scholar.pk]), reverse("phd:awards")):
        assert client.get(url).status_code == 403, url


# --- progress report sign-off: the scholar's supervisors and the coordinator --------------------------------------

def submitted_report(scholar, student):
    from django.core.files.uploadedfile import SimpleUploadedFile

    report = Milestone.objects.create(scholar=scholar, kind="progress_report", due_on=timezone.localdate() + datetime.timedelta(days=3))
    return services.submit_report(report, student.user, SimpleUploadedFile("report.pdf", PDF, content_type="application/pdf"))


def test_supervisors_and_the_coordinator_sign_off_and_nobody_else(scholar, student, faculty, coordinator, office, dean, admin, make_user):
    stranger = make_user("other@test.example", "faculty")
    report = submitted_report(scholar, student)
    for person in (office, dean, admin, stranger):
        with pytest.raises(PermissionDenied):
            services.sign_off(report, person)
        with pytest.raises(PermissionDenied):
            services.send_back(report, person, "No")
    services.sign_off(report, coordinator, "Fine")
    assert Milestone.objects.get(pk=report.pk).status == "completed"
    second = submitted_report(scholar, student)
    services.sign_off(second, faculty.user, "Good")
    assert Milestone.objects.get(pk=second.pk).supervisor_signed_off


def test_office_staff_get_403_when_they_post_a_sign_off(scholar, student, office, client):
    report = submitted_report(scholar, student)
    client.force_login(office)
    assert client.post(reverse("phd:scholar", args=[scholar.pk]), {"action": "sign_off", "milestone": str(report.pk)}).status_code == 403
    assert Milestone.objects.get(pk=report.pk).status == "submitted"


# --- the award: the coordinator records, the Dean approves ---------------------------------------------------------

def test_recording_a_viva_waits_for_the_dean_and_does_not_award(viva, scholar, coordinator, dean, chain):
    award = awards.record_viva(viva, coordinator, "Recommended for award")
    scholar.refresh_from_db()
    viva.refresh_from_db()
    assert scholar.stage == "research" and viva.status == "completed" and not viva.is_public
    assert award.status == "pending" and award.current_step_def().role_id == "dean" and award.recorded_by == coordinator
    assert Notification.objects.filter(user=dean, title__startswith="PhD award waiting").exists()
    with pytest.raises(services.PhDProblem):
        awards.record_viva(viva, coordinator)  # not twice


def test_completing_a_viva_goes_the_same_way(viva, scholar, coordinator, chain):
    services.complete(viva, coordinator, "Recommended for award")
    assert PhDAward.objects.get().status == "pending" and PhDScholar.objects.get(pk=scholar.pk).stage == "research"


def test_a_coordinator_cannot_record_the_viva_of_their_own_scholar(viva, scholar, own_coordinator, coordinator, chain, client):
    with pytest.raises(services.PhDProblem):
        awards.record_viva(viva, own_coordinator)
    client.force_login(own_coordinator)
    page = client.post(reverse("phd:scholar", args=[scholar.pk]), {"action": "complete", "milestone": str(viva.pk)}, follow=True)
    assert page.status_code == 200 and "You supervise this scholar" in page.content.decode()
    viva.refresh_from_db()
    assert viva.status == "scheduled" and not PhDAward.objects.exists()
    awards.record_viva(viva, coordinator)  # another coordinator can
    assert PhDAward.objects.get().recorded_by == coordinator


def test_only_a_coordinator_records_a_viva(viva, office, dean, admin, faculty, chain, client):
    for person in (office, dean, admin, faculty.user):
        with pytest.raises(PermissionDenied):
            awards.record_viva(viva, person)
    client.force_login(office)
    assert client.post(reverse("phd:scholar", args=[viva.scholar_id]), {"action": "complete", "milestone": str(viva.pk)}).status_code == 403
    assert not PhDAward.objects.exists()


def test_the_dean_approves_and_only_then_the_stage_becomes_awarded(viva, scholar, coordinator, dean, chain, django_capture_on_commit_callbacks):
    from modules.notices.models import Notice

    award = awards.record_viva(viva, coordinator, "Recommended for award")
    with django_capture_on_commit_callbacks(execute=True):
        assert awards.decide(award, dean, "approve") == "approved"
    scholar.refresh_from_db()
    viva.refresh_from_db()
    award.refresh_from_db()
    assert scholar.stage == "awarded" and viva.is_public and award.status == "approved" and award.decided_by == dean
    event = AuditEvent.objects.get(object_type="phd.PhDAward", object_id=str(award.pk), action="approve", summary__startswith="Degree awarded")
    assert event.changes["before"]["stage"] == "research" and event.changes["after"]["stage"] == "awarded"
    assert event.changes["after"]["recorded_by"] == coordinator.full_name and event.changes["after"]["approved_by"] == dean.full_name
    assert Notification.objects.filter(user=coordinator, title__startswith="Degree awarded").exists()
    notice = Notice.objects.get(category="phd")
    assert notice.is_public and "PhD awarded" in notice.title and scholar.student.full_name in notice.title


def test_nobody_but_the_dean_approves_and_never_the_recorder_or_a_supervisor(viva, scholar, student, faculty, coordinator, office, admin, make_user, chain):
    both = make_user("both@test.example", "faculty", "phd_coordinator", "dean", first_name="Both")  # coordinator and Dean in one person
    award = awards.record_viva(viva, both, "Recommended for award")
    assert approvals.can_act(both, award) is False
    with pytest.raises(PermissionDenied):
        awards.decide(award, both, "approve")
    supervisor_dean = faculty.user
    supervisor_dean.role_assignments.create(role_id="dean")
    supervisor_dean.clear_role_cache()
    for person in (supervisor_dean, coordinator, office, admin, student.user):
        assert approvals.can_act(person, award) is False, person
        with pytest.raises(PermissionDenied):
            awards.decide(award, person, "approve")
    scholar.refresh_from_db()
    assert scholar.stage == "research"


def test_on_the_awards_page_only_the_dean_can_decide(viva, scholar, coordinator, dean, office, admin, chain, client):
    award = awards.record_viva(viva, coordinator)
    url = reverse("phd:award_decide", args=[award.pk])
    for person in (coordinator, office, admin):
        client.force_login(person)
        assert client.post(url, {"decision": "approve"}).status_code == 403, person
    assert PhDScholar.objects.get(pk=scholar.pk).stage == "research"
    client.force_login(coordinator)
    assert client.get(reverse("phd:awards")).status_code == 200  # the coordinator sees where it stands
    client.force_login(dean)
    assert client.post(url, {"decision": "approve"}).status_code == 302
    assert PhDScholar.objects.get(pk=scholar.pk).stage == "awarded"


def test_a_rejected_award_puts_the_viva_back_and_the_coordinator_can_record_again(viva, scholar, coordinator, dean, chain):
    award = awards.record_viva(viva, coordinator, "Recommended for award")
    with pytest.raises(services.PhDProblem):
        awards.decide(award, dean, "reject", "")  # a reason is needed
    assert awards.decide(award, dean, "reject", "The examiners' report is missing.") == "rejected"
    viva.refresh_from_db()
    scholar.refresh_from_db()
    assert viva.status == "scheduled" and scholar.stage == "research" and "report is missing" in viva.notes
    assert Notification.objects.filter(user=coordinator, title__startswith="Award not approved").exists()
    assert awards.record_viva(viva, coordinator, "Examiners' report attached").status == "pending"


def test_a_missing_or_empty_award_chain_refuses_instead_of_awarding(viva, scholar, coordinator, roles):
    with pytest.raises(services.PhDProblem):
        awards.record_viva(viva, coordinator)
    ApprovalPolicy.objects.create(key="phd-award", name="Award")  # no step would approve itself
    with pytest.raises(services.PhDProblem):
        awards.record_viva(viva, coordinator)
    viva.refresh_from_db()
    assert viva.status == "scheduled" and not PhDAward.objects.exists() and PhDScholar.objects.get(pk=scholar.pk).stage == "research"


# --- the public notice -------------------------------------------------------------------------------------------------------

def test_a_viva_is_never_public_when_scheduled_but_a_seminar_still_is(scholar, coordinator, client, django_capture_on_commit_callbacks):
    from modules.notices.models import Notice

    with django_capture_on_commit_callbacks(execute=True):
        viva = services.schedule(scholar, "viva", future(), "Conference Room", coordinator, is_public=True)  # even when asked
        seminar = services.schedule(scholar, "pre_submission", future(), "Committee Room", coordinator)
    assert not viva.is_public and seminar.is_public
    titles = list(Notice.objects.filter(category="phd").values_list("title", flat=True))
    assert len(titles) == 1 and titles[0].startswith("Pre-submission seminar")
    page = client.get(reverse("phd:public")).content.decode()
    assert "Viva voce" not in page


def test_the_viva_joins_the_public_page_only_after_the_award_is_approved(viva, scholar, coordinator, dean, chain, client, django_capture_on_commit_callbacks):
    award = awards.record_viva(viva, coordinator)
    assert "Saving among gig workers" not in client.get(reverse("phd:public")).content.decode()
    with django_capture_on_commit_callbacks(execute=True):
        awards.decide(award, dean, "approve")
    assert "Saving among gig workers" in client.get(reverse("phd:public")).content.decode()


# --- menus match pages --------------------------------------------------------------------------------------------------------

def test_menus_and_pages_agree_for_the_award(dean, coordinator, office, admin, client):
    from core.modules import registry

    def urls(user, portal):
        return [item.url() for _, items in registry.nav_for(user, portal) for item in items]

    assert reverse("phd:awards") in urls(dean, "office") and reverse("phd:awards") in urls(coordinator, "faculty")
    assert reverse("phd:awards") not in urls(office, "office")
    client.force_login(office)
    assert client.get(reverse("phd:awards")).status_code == 403
