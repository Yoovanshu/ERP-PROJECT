"""Service Desk rules: who may ask, how approval issues a numbered letter, and the public check."""
import datetime
import os

import pytest
from django.urls import reverse

from core import approvals
from modules.services import services
from modules.services.forms import parse_questions
from modules.services.models import IssuedDocument, LibraryCard, ServiceRequest, ServiceType
from modules.services.seed import seed_reference

PROFILE = {"fathers_name": "Ravi Rao", "date_of_birth": "2003-05-12", "gender": "Female", "blood_group": "B+"}


@pytest.fixture
def desk(db, roles, structure, monkeypatch):
    """Service types from the reference seed, a verified profile, and a fast fake PDF."""
    seed_reference()
    monkeypatch.setattr(services, "profile_values", lambda student: dict(PROFILE))
    monkeypatch.setattr(services, "missing_for", lambda student, stype: [])
    monkeypatch.setattr(services, "pdf_bytes", lambda html: b"%PDF-1.4 test")
    return {t.key: t for t in ServiceType.objects.all()}


def test_approval_issues_a_numbered_letter(desk, student, office):
    req = services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)
    assert req.status == "submitted" and req.due_on > datetime.date(2000, 1, 1)
    assert approvals.can_act(office, req) and not approvals.can_act(student.user, req)
    assert approvals.decide(office, req, "approve") == "approved"
    req.refresh_from_db()
    doc = IssuedDocument.objects.get(request=req)
    assert req.status == "issued"
    assert doc.serial_no == f"FCB/BON/{services.academic_year_label()}/0001"
    assert doc.file and doc.is_valid and doc.valid_until
    second = services.submit_request(student, desk["bonafide"], "Education loan", {}, student.user)
    approvals.decide(office, second, "approve")
    assert IssuedDocument.objects.get(request=second).serial_no.endswith("/0002")


def test_a_missing_pdf_engine_leaves_the_request_approved_and_the_letter_waits(desk, student, office, monkeypatch):
    def no_engine(html):
        raise services.PdfEngineMissing("no pdf engine")

    monkeypatch.setattr(services, "pdf_bytes", no_engine)
    req = services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)
    assert approvals.decide(office, req, "approve") == "approved"
    req.refresh_from_db()
    assert req.status == "approved" and not IssuedDocument.objects.filter(request=req).exists()
    monkeypatch.setattr(services, "pdf_bytes", lambda html: b"%PDF-1.4 test")  # the engine is installed later
    services.issue_document(req, office)
    req.refresh_from_db()
    assert req.status == "issued" and IssuedDocument.objects.filter(request=req).exists()


def test_the_office_page_says_so_when_the_pdf_engine_is_missing(desk, student, office, monkeypatch, client):
    def no_engine(html):
        raise services.PdfEngineMissing("This computer cannot make PDFs yet")

    monkeypatch.setattr(services, "pdf_bytes", no_engine)
    req = services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)
    approvals.decide(office, req, "approve")
    client.force_login(office)
    page = client.post(reverse("services:office_request", args=[req.pk]), {"action": "issue"}, follow=True)
    assert page.status_code == 200 and "cannot make PDFs yet" in page.content.decode()


def test_one_open_request_per_kind_and_programme_limits(desk, student, make_user):
    services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)
    with pytest.raises(services.DeskProblem):  # already has one in progress
        services.submit_request(student, desk["bonafide"], "Education loan", {}, student.user)
    with pytest.raises(services.DeskProblem):  # purpose must come from the list
        services.submit_request(student, desk["character"], "Something not on the list", {}, student.user)
    assert desk["noc-internship"] in services.catalogue_for(student)  # MBA students may ask for an NOC
    from modules.academics.models import Batch, Programme, Section
    from modules.people.models import Student

    phd = Programme.objects.create(code="phd", short_name="PhD", name="PhD in Commerce", student_type_id="PHD", level="doctoral", order=5)
    batch = Batch.objects.create(programme=phd, label="2024", intake_year=2024, expected_end_year=2029)
    scholar = Student.objects.create(user=make_user("scholar@test.example", "student"), student_type_id="PHD", programme=phd, batch=batch,
                                     section=Section.objects.create(batch=batch, label=""), full_name="Kiran Das", status="active")
    assert desk["noc-internship"] not in services.catalogue_for(scholar)  # scholars may not
    with pytest.raises(services.DeskProblem):
        services.submit_request(scholar, desk["noc-internship"], "Summer internship", {}, scholar.user)


def test_dean_step_and_collection(desk, student, office, make_user):
    dean = make_user("dean@test.example", "dean")
    req = services.submit_request(student, desk["character"], "Employment", {}, student.user)
    assert approvals.decide(office, req, "approve") == "next"
    assert not approvals.can_act(office, req) and approvals.can_act(dean, req)
    assert approvals.decide(dean, req, "approve") == "approved"
    req.refresh_from_db()
    assert req.status == "ready_to_collect"  # signed paper copy
    assert [row["state"] for row in req.approval_progress()] == ["done", "done"]
    services.mark_collected(req, office)
    assert ServiceRequest.objects.get(pk=req.pk).status == "collected"


def test_send_back_needs_a_reason_and_frees_the_student(desk, student, office):
    req = services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)
    with pytest.raises(ValueError):
        approvals.decide(office, req, "return", "")
    approvals.decide(office, req, "return", "Father's name does not match.")
    req.refresh_from_db()
    assert req.status == "returned" and req.decision_note
    services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)  # may ask again


def test_library_card_is_created_when_approved(desk, student, office, django_capture_on_commit_callbacks):
    old = services.issue_library_card(student)
    with django_capture_on_commit_callbacks(execute=True):
        req = services.submit_request(student, desk["library-card"], "Lost card", {}, student.user)
        approvals.decide(office, req, "approve")
    req.refresh_from_db()
    old.refresh_from_db()
    assert old.status == "lost"
    card = LibraryCard.objects.get(student=student, status="active")
    assert req.status == "ready_to_collect" and req.details["card_no"] == card.card_no


def test_letter_words_follow_the_profile(desk, student, monkeypatch):
    context = services.document_context(student)
    assert (context["relation"], context["their"], context["them"]) == ("daughter", "her", "her")
    assert context["dob"] == "12 May 2003"
    monkeypatch.setattr(services, "profile_values", lambda s: {"gender": "Prefer not to say"})
    context = services.document_context(student)
    assert (context["relation"], context["their"]) == ("child", "their")


def test_public_check_shows_valid_then_withdrawn(desk, student, office, client):
    req = services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)
    approvals.decide(office, req, "approve")
    doc = IssuedDocument.objects.get(request=req)
    page = client.get(f"/verify/{doc.verify_token}/").content.decode()
    assert "Genuine and valid" in page and "Asha Rao" in page
    # By hand, the serial number needs the verification code with it (a serial alone shows nothing: see test_desk_roles.py).
    assert "Genuine and valid" in client.get("/verify/", {"serial": doc.serial_no, "code": doc.verify_token}).content.decode()
    services.revoke(doc, "Issued with a wrong date of birth", office)
    page = client.get(f"/verify/{doc.verify_token}/").content.decode()
    assert "Withdrawn" in page and "wrong date of birth" not in page  # the reason stays inside the office
    assert "No document matches" in client.get("/verify/", {"serial": "FCB/BON/1999-00/0001", "code": doc.verify_token}).content.decode()


def test_students_only_see_their_own_requests(desk, student, office, make_user, client):
    req = services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)
    other = make_user("other@test.example", "student")
    client.force_login(other)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    assert client.get(f"/portal/services/requests/{req.pk}/").status_code in (403, 404)


def test_serials_restart_each_academic_year(db):
    assert services.next_serial("FCB/TST", datetime.date(2025, 8, 1)) == "FCB/TST/2025-26/0001"
    assert services.next_serial("FCB/TST", datetime.date(2026, 3, 1)) == "FCB/TST/2025-26/0002"
    assert services.next_serial("FCB/TST", datetime.date(2026, 7, 1)) == "FCB/TST/2026-27/0001"


def test_extra_questions_from_plain_lines():
    rows = parse_questions("Organisation\nStarts on (date)\nWhat the project is about (long)\n")
    assert [(r["key"], r["type"]) for r in rows] == [("organisation", "text"), ("starts_on", "date"), ("what_the_project_is_about", "long")]


def test_real_pdf_renders(db, roles, student):
    seed_reference()
    stype = ServiceType.objects.get(key="bonafide")
    html = services.render_document(stype.template, services.document_context(student, None, "FCB/BON/2026-27/0001", "tok"))
    try:
        data = services.pdf_bytes(html)
    except services.PdfEngineMissing:
        if os.environ.get("FCB_REQUIRE_PDF"):  # the GitHub checks promise PDFs on Linux and Windows: a missing engine there is a failure
            raise
        pytest.skip("The PDF engine (WeasyPrint with Pango) is not installed on this computer.")
    assert data[:4] == b"%PDF"
