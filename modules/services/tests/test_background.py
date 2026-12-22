"""Letters and ID card sheets made by the worker: the request is "being prepared", then issued, and nothing waits for ever."""
import datetime
import io

import pytest
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from core import approvals
from core.models import StoredFile
from modules.services import background, services
from modules.services.models import CardSheet, IssuedDocument, ServiceRequest, ServiceType
from modules.services.seed import seed_reference

from .samples import PROFILE


@pytest.fixture
def desk(db, roles, structure, monkeypatch, settings):
    """Service types from the seed, a verified profile, a fast fake PDF, and the way production runs: the worker makes the PDFs."""
    seed_reference()
    settings.FCB_ASYNC_TASKS = True
    monkeypatch.setattr(services, "profile_values", lambda student: dict(PROFILE))
    monkeypatch.setattr(services, "missing_for", lambda student, stype: [])
    monkeypatch.setattr(services, "pdf_bytes", lambda html: b"%PDF-1.4 test")
    return {t.key: t for t in ServiceType.objects.all()}


@pytest.fixture
def approved(desk, student, office):
    """A bonafide request the office has approved: with a worker, it is waiting for its PDF."""
    req = services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)
    assert approvals.decide(office, req, "approve") == "approved"
    req.refresh_from_db()
    return req


def staff_client(client, user):
    client.force_login(user)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    return client


# --- letters ---------------------------------------------------------------------------------------------------

def test_approving_marks_the_request_being_prepared_and_makes_no_document_yet(approved, office):
    assert approved.status == "issuing" and approved.issuer == office and approved.is_open
    assert not IssuedDocument.objects.filter(request=approved).exists()


def test_the_worker_makes_the_letter_numbers_it_and_publishes_the_event(approved, django_capture_on_commit_callbacks, monkeypatch):
    from core import events

    seen = []
    monkeypatch.setitem(events._handlers, "document.issued", [lambda **payload: seen.append(payload)])  # only for this test
    with django_capture_on_commit_callbacks(execute=True):
        assert background.issue_pending() == 1
    approved.refresh_from_db()
    doc = IssuedDocument.objects.get(request=approved)
    assert approved.status == "issued" and doc.serial_no.startswith("FCB/BON/") and doc.file_id and doc.issued_by == approved.issuer
    assert seen and seen[-1]["document_id"] == str(doc.pk)


def test_the_student_is_told_when_the_document_is_ready(approved, student):
    from core.models import Notification

    background.issue_pending()
    assert Notification.objects.filter(user=student.user, title__icontains="issued").exists()


def test_a_letter_is_never_made_twice(approved):
    assert background.issue_pending() == 1
    assert background.issue_pending() == 0
    assert IssuedDocument.objects.filter(request=approved).count() == 1


def test_the_oldest_approval_goes_first_and_the_limit_is_kept(desk, student, office, make_user):
    from modules.people.models import Student

    first = services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)
    other_user = make_user("second@test.example", "student")
    other = Student.objects.create(user=other_user, student_type_id="MBA", programme=student.programme, batch=student.batch, section=student.section,
                                   full_name="Bela Das", email=other_user.email, status="active", classifier_confirmed=True)
    second = services.submit_request(other, desk["bonafide"], "Education loan", {}, other_user)
    approvals.decide(office, first, "approve")
    approvals.decide(office, second, "approve")
    assert background.issue_pending(limit=1) == 1
    first.refresh_from_db(), second.refresh_from_db()
    assert (first.status, second.status) == ("issued", "issuing")
    assert first.issue_error == ""


def test_a_missing_pdf_engine_sends_the_request_back_to_the_office_with_the_reason(approved, monkeypatch):
    def no_engine(html):
        raise services.PdfEngineMissing("This computer cannot make PDFs yet")

    monkeypatch.setattr(services, "pdf_bytes", no_engine)
    assert background.issue_pending() == 1
    approved.refresh_from_db()
    assert approved.status == "approved" and "cannot make PDFs yet" in approved.issue_error
    assert not IssuedDocument.objects.filter(request=approved).exists()
    assert background.issue_pending() == 0  # nothing waits for ever, and nothing is retried that cannot pass by itself


def test_a_letter_template_that_is_not_allowed_goes_back_to_the_office_too(approved):
    stype = approved.service_type
    stype.template.html = "<script>alert(1)</script>"
    stype.template.save()
    background.issue_pending()
    approved.refresh_from_db()
    assert approved.status == "approved" and "script" in approved.issue_error


def test_a_failure_that_may_pass_is_tried_again_after_a_pause_and_then_given_back(approved, monkeypatch, settings):
    settings.FCB = {**settings.FCB, "DOCUMENT_MAX_ATTEMPTS": 2}
    calls = []

    def flaky(html):
        calls.append(1)
        raise OSError("No space left on device")

    monkeypatch.setattr(services, "pdf_bytes", flaky)
    assert background.issue_pending() == 1
    approved.refresh_from_db()
    assert approved.status == "issuing" and approved.issue_attempts == 1 and "again" in approved.issue_error
    assert background.issue_pending() == 0  # it waits 30 seconds
    ServiceRequest.objects.filter(pk=approved.pk).update(updated_at=timezone.now() - datetime.timedelta(seconds=60))
    assert background.issue_pending() == 1
    approved.refresh_from_db()
    assert approved.status == "approved" and "2 tries" in approved.issue_error and len(calls) == 2
    # the serial number taken by the failed tries was not used up: the savepoint undid it
    monkeypatch.setattr(services, "pdf_bytes", lambda html: b"%PDF-1.4 test")
    services.start_issue(approved, approved.issuer)
    background.issue_pending()
    assert IssuedDocument.objects.get(request=approved).serial_no.endswith("/0001")


def test_the_office_presses_issue_after_the_fix_and_it_is_queued_again(approved, office, monkeypatch, client):
    monkeypatch.setattr(services, "pdf_bytes", lambda html: (_ for _ in ()).throw(services.PdfEngineMissing("not yet")))
    background.issue_pending()
    monkeypatch.setattr(services, "pdf_bytes", lambda html: b"%PDF-1.4 test")
    page = staff_client(client, office).post(reverse("services:office_request", args=[approved.pk]), {"action": "issue"}, follow=True)
    assert "being prepared" in page.content.decode().lower()
    approved.refresh_from_db()
    assert approved.status == "issuing" and approved.issue_error == "" and approved.issue_attempts == 0
    background.issue_pending()
    approved.refresh_from_db()
    assert approved.status == "issued"


def test_whoever_asked_for_a_document_cannot_queue_its_issue(approved, student):
    ServiceRequest.objects.filter(pk=approved.pk).update(status="approved")
    approved.refresh_from_db()
    with pytest.raises(PermissionDenied):
        services.start_issue(approved, student.user)


def test_the_kind_of_request_that_issues_at_once_is_prepared_by_the_worker_too(desk, student):
    stype = desk["bonafide"]
    stype.auto_issue = True
    stype.save()
    req = services.submit_request(student, stype, "Passport application", {}, student.user)
    assert req.status == "issuing" and req.issuer is None
    background.issue_pending()
    req.refresh_from_db()
    assert req.status == "issued" and IssuedDocument.objects.get(request=req).issued_by is None


def test_without_a_worker_the_letter_is_made_inside_the_approval_as_before(desk, student, office, settings):
    settings.FCB_ASYNC_TASKS = False
    req = services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)
    approvals.decide(office, req, "approve")
    req.refresh_from_db()
    assert req.status == "issued" and IssuedDocument.objects.filter(request=req).exists()


def test_a_second_request_cannot_be_made_while_the_first_is_being_prepared(approved, desk, student):
    with pytest.raises(services.DeskProblem):
        services.submit_request(student, desk["bonafide"], "Education loan", {}, student.user)


# --- pages ---------------------------------------------------------------------------------------------------------

def test_the_student_sees_that_the_document_is_being_prepared_and_the_page_polls(approved, student, client):
    page = staff_client(client, student.user).get(reverse("services:request", args=[approved.pk])).content.decode()
    assert "Your document is being prepared" in page and reverse("services:request_status", args=[approved.pk]) in page
    desk_page = client.get(reverse("services:desk")).content.decode()
    assert "Being prepared" in desk_page


def test_the_status_poll_says_nothing_yet_and_then_reloads_the_page(approved, student, client):
    staff_client(client, student.user)
    url = reverse("services:request_status", args=[approved.pk])
    assert client.get(url).status_code == 204
    background.issue_pending()
    done = client.get(url)
    assert done.status_code == 200 and done["HX-Refresh"] == "true"
    assert "Download PDF" in client.get(reverse("services:request", args=[approved.pk])).content.decode()


def test_another_student_cannot_poll_someone_elses_request(approved, make_user, client):
    other = make_user("other@test.example", "student")
    assert staff_client(client, other).get(reverse("services:request_status", args=[approved.pk])).status_code == 403


def test_the_office_page_shows_the_reason_a_letter_could_not_be_made(approved, office, monkeypatch, client):
    monkeypatch.setattr(services, "pdf_bytes", lambda html: (_ for _ in ()).throw(services.PdfEngineMissing("The PDF engine did not start")))
    background.issue_pending()
    page = staff_client(client, office).get(reverse("services:office_request", args=[approved.pk])).content.decode()
    assert "could not be made yet" in page and "The PDF engine did not start" in page and "Issue now" in page


def test_the_office_page_of_a_request_being_prepared_has_no_issue_button_and_no_step_message(approved, office, client):
    page = staff_client(client, office).get(reverse("services:office_request", args=[approved.pk])).content.decode()
    assert "The letter is being prepared" in page and "Issue now" not in page and "Only someone with the" not in page


# --- ID card sheets --------------------------------------------------------------------------------------------------

@pytest.fixture
def cards_page(client, office):
    staff_client(client, office)
    return reverse("services:cards")


def test_printing_a_class_queues_a_sheet_and_the_worker_makes_the_file(desk, student, office, client, cards_page):
    response = client.post(cards_page, {"action": "print", "section": student.section_id}, follow=True)
    assert "Making the print file for 1 students" in response.content.decode() or "Making the print file for 1 student" in response.content.decode()
    sheet = CardSheet.objects.get()
    assert sheet.status == "queued" and sheet.kind == "print" and sheet.selection["student_ids"] == [str(student.pk)]
    assert not IssuedDocument.objects.filter(student=student).exists()  # nothing is numbered until the worker makes the sheet
    assert background.process_card_sheets() == 1
    sheet.refresh_from_db()
    assert sheet.status == "done" and sheet.cards == 1 and sheet.file_id and sheet.file.owner_id is None
    assert IssuedDocument.objects.filter(student=student, service_type__key="id-card").count() == 1


def test_the_sheet_opens_for_office_staff_from_the_cards_page_and_for_nobody_else(desk, student, office, make_user, client, cards_page):
    client.post(cards_page, {"action": "print", "section": student.section_id})
    background.process_card_sheets()
    sheet = CardSheet.objects.get()
    assert "Print files" in client.get(cards_page).content.decode()
    url = reverse("core:stored_file", args=[sheet.file_id])
    assert client.get(url).status_code == 200  # the person who asked, who holds the office role
    colleague = make_user("colleague@test.example", "office_staff")
    assert staff_client(client, colleague).get(url).status_code == 200  # another office staff member
    dean = make_user("dean@test.example", "dean")
    assert staff_client(client, dean).get(url).status_code == 403
    assert staff_client(client, student.user).get(url).status_code == 403


def test_the_same_students_are_not_queued_twice_while_a_sheet_is_waiting(desk, student, client, cards_page):
    client.post(cards_page, {"action": "print", "section": student.section_id})
    again = client.post(cards_page, {"action": "print", "section": student.section_id}, follow=True)
    assert "already being made" in again.content.decode() and CardSheet.objects.count() == 1


def test_replacement_requests_are_being_prepared_while_their_sheet_is_made_then_ready_to_collect(desk, student, office, client, cards_page):
    stype = desk["id-card"]
    old = services.id_cards_pdf([student], office)
    assert old
    old_card = IssuedDocument.objects.get(student=student, service_type=stype)
    req = services.submit_request(student, stype, "Lost", {}, student.user)
    approvals.decide(office, req, "approve")
    req.refresh_from_db()
    assert req.status == "approved"
    client.post(cards_page, {"action": "replacements"})
    req.refresh_from_db()
    assert req.status == "issuing" and CardSheet.objects.get().kind == "replacements"
    assert "No approved replacement requests" in client.post(cards_page, {"action": "replacements"}, follow=True).content.decode()
    background.process_card_sheets()
    req.refresh_from_db()
    old_card.refresh_from_db()
    assert req.status == "ready_to_collect" and old_card.revoked_at  # the old card stops verifying
    assert CardSheet.objects.get().status == "done"


def test_a_sheet_that_cannot_be_made_is_kept_with_its_reason_and_gives_the_requests_back(desk, student, office, client, cards_page, monkeypatch):
    stype = desk["id-card"]
    services.id_cards_pdf([student], office)
    req = services.submit_request(student, stype, "Lost", {}, student.user)
    approvals.decide(office, req, "approve")
    client.post(cards_page, {"action": "replacements"})
    monkeypatch.setattr(services, "pdf_bytes", lambda html: (_ for _ in ()).throw(services.PdfEngineMissing("The PDF engine is missing")))
    assert background.process_card_sheets() == 1
    sheet = CardSheet.objects.get()
    req.refresh_from_db()
    assert sheet.status == "failed" and "PDF engine is missing" in sheet.last_error and req.status == "approved"
    assert background.process_card_sheets() == 0 and CardSheet.objects.count() == 1


def test_a_sheet_that_fails_for_a_passing_reason_is_tried_again_then_given_up(desk, student, client, cards_page, monkeypatch, settings):
    settings.FCB = {**settings.FCB, "DOCUMENT_MAX_ATTEMPTS": 2}
    client.post(cards_page, {"action": "print", "section": student.section_id})
    monkeypatch.setattr(services, "pdf_bytes", lambda html: (_ for _ in ()).throw(OSError("disk full")))
    assert background.process_card_sheets() == 1
    sheet = CardSheet.objects.get()
    assert sheet.status == "queued" and sheet.attempts == 1 and "disk full" in sheet.last_error
    assert background.process_card_sheets() == 0  # it waits 30 seconds before the next try
    CardSheet.objects.filter(pk=sheet.pk).update(updated_at=timezone.now() - datetime.timedelta(seconds=60))
    assert background.process_card_sheets() == 1
    sheet.refresh_from_db()
    assert sheet.status == "failed" and "2 tries" in sheet.last_error
    assert not IssuedDocument.objects.filter(student=student).exists()  # the savepoint undid the numbers the failed tries took


def test_without_a_worker_the_cards_page_still_returns_the_pdf_at_once(desk, student, office, client, cards_page, settings):
    settings.FCB_ASYNC_TASKS = False
    response = client.post(cards_page, {"action": "print", "section": student.section_id})
    assert response.status_code == 200 and response["Content-Type"] == "application/pdf" and not CardSheet.objects.exists()


def test_the_sheet_poll_is_for_office_staff_only_and_reloads_when_nothing_is_waiting(desk, student, client, cards_page, make_user):
    client.post(cards_page, {"action": "print", "section": student.section_id})
    url = reverse("services:sheets_status")
    assert client.get(url).status_code == 204
    background.process_card_sheets()
    assert client.get(url)["HX-Refresh"] == "true"
    assert staff_client(client, student.user).get(url).status_code == 403


def test_anonymising_a_student_seals_the_sheets_that_held_their_card(desk, student, office, make_user, client, cards_page):
    from core import personal_data
    from core.personal_files import is_sealed_name

    client.post(cards_page, {"action": "print", "section": student.section_id})
    background.process_card_sheets()
    sheet = CardSheet.objects.get()
    officer = make_user("dpo@test.example", "faculty", "data_protection_officer")
    summary = personal_data.anonymise_person(student.user, "Rights request SR-9", officer)
    sheet.refresh_from_db()
    assert summary.get("services.CardSheet") == 1 and is_sealed_name(sheet.file.file.name) and sheet.file.owner_id is None
    assert CardSheet.objects.count() == 1 and sheet.cards == 1  # the row stays as the record of what was printed
    assert personal_data.anonymise_person(student.user, "Rights request SR-9", officer).get("services.CardSheet") is None  # safe to run twice


def test_the_worker_runs_both_tasks_through_the_module_hook(desk, student, office, client, cards_page):
    client.post(cards_page, {"action": "print", "section": student.section_id})
    req = services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)
    approvals.decide(office, req, "approve")
    call_command("run_worker", "--once", stdout=io.StringIO(), stderr=io.StringIO())
    req.refresh_from_db()
    assert req.status == "issued" and CardSheet.objects.get().status == "done"
    assert StoredFile.objects.count() == 2
