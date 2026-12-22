"""A Service Desk request that is cancelled, rejected, sent back or already issued cannot be decided again, through the page or the engine."""
import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core import approvals
from modules.services import services
from modules.services.models import IssuedDocument, ServiceRequest
from modules.services.seed import seed_reference

from .samples import PROFILE


@pytest.fixture
def bonafide(db, roles, structure, monkeypatch):
    seed_reference()
    monkeypatch.setattr(services, "profile_values", lambda student: dict(PROFILE))
    monkeypatch.setattr(services, "missing_for", lambda student, stype: [])
    monkeypatch.setattr(services, "pdf_bytes", lambda html: b"%PDF-1.4 test")
    from modules.services.models import ServiceType

    return ServiceType.objects.get(key="bonafide")


@pytest.fixture
def req(bonafide, student):
    return services.submit_request(student, bonafide, "Passport application", {}, student.user)


@pytest.fixture
def clerk(make_user):
    return make_user("clerk2@test.example", "office_staff")


def post_decision(client, who, request, decision, comment=""):
    client.force_login(who)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    return client.post(reverse("services:decide", args=[request.pk]), {"decision": decision, "comment": comment})


def test_a_cancelled_request_cannot_be_approved_or_issued(req, student, office, client):
    services.cancel(req, student.user)
    post_decision(client, office, req, "approve")
    req.refresh_from_db()
    assert req.status == "cancelled" and not IssuedDocument.objects.filter(request=req).exists()
    assert approvals.can_act(office, req) is False


def test_a_rejected_request_cannot_be_approved_later_by_another_clerk(req, office, clerk, client):
    approvals.decide(office, req, "reject", "Your father's name does not match")
    post_decision(client, clerk, req, "approve")
    req.refresh_from_db()
    assert req.status == "rejected" and not IssuedDocument.objects.filter(request=req).exists()


def test_an_issued_request_cannot_be_rejected_and_its_letter_stays_valid(req, office, client):
    approvals.decide(office, req, "approve")
    req.refresh_from_db()
    assert req.status == "issued"
    post_decision(client, office, req, "reject", "Oops")
    req.refresh_from_db()
    assert req.status == "issued" and IssuedDocument.objects.get(request=req).is_valid
    with pytest.raises(PermissionDenied):
        approvals.decide(office, req, "approve")


def test_a_request_sent_back_cannot_be_decided_until_the_student_asks_again(req, office, clerk):
    approvals.decide(office, req, "return", "Add your father's name to your profile")
    req.refresh_from_db()
    assert req.status == "returned"
    with pytest.raises(PermissionDenied):
        approvals.decide(clerk, req, "approve")


def test_a_waiting_request_is_still_approved_and_issued(req, office, clerk, client):
    assert approvals.can_act(clerk, req) is True
    post_decision(client, clerk, req, "approve")
    req.refresh_from_db()
    assert req.status == "issued" and IssuedDocument.objects.filter(request=req).count() == 1
    assert ServiceRequest.objects.filter(status="issued").count() == 1
