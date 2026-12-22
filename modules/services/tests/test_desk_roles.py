"""Service Desk rules from the permission matrix: the Dean owns the approval chain, office staff own the rest, the issuer is never the
requester, a revoked document keeps its reason inside the office, and /verify/ needs the unguessable code, not just the serial."""
import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core import approvals
from core.models import ApprovalPolicy, AuditEvent
from modules.services import services, verification
from modules.services.models import DocumentTemplate, IssuedDocument, ServiceType
from modules.services.seed import seed_reference

PROFILE = {"fathers_name": "Ravi Rao", "date_of_birth": "2003-05-12", "gender": "Female", "blood_group": "B+"}
OFFICE_PAGES = ["services:queue", "services:cards", "services:types"]


@pytest.fixture
def desk(db, roles, structure, monkeypatch):
    seed_reference()
    monkeypatch.setattr(services, "profile_values", lambda student: dict(PROFILE))
    monkeypatch.setattr(services, "missing_for", lambda student, stype: [])
    monkeypatch.setattr(services, "pdf_bytes", lambda html: b"%PDF-1.4 test")
    return {t.key: t for t in ServiceType.objects.all()}


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dara")


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin", first_name="Asha")


@pytest.fixture
def clerk2(make_user):
    return make_user("clerk2@test.example", "office_staff", first_name="Divya")


@pytest.fixture
def issued(desk, student, office):
    """A bonafide issued to the student by the office."""
    req = services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)
    approvals.decide(office, req, "approve")
    return IssuedDocument.objects.get(request=req)


def type_post(stype, **changes):
    data = {"name": stype.name, "key": stype.key, "description": stype.description, "icon": stype.icon, "tone": stype.tone,
            "template": str(stype.template_id or ""), "approval_policy": str(stype.approval_policy_id or ""), "target_days": stype.target_days,
            "serial_prefix": stype.serial_prefix, "order": stype.order, "is_active": "on", "purposes_text": "\n".join(stype.purposes),
            "questions_text": "", "keys_text": ", ".join(stype.required_field_keys)}
    if stype.auto_issue:
        data["auto_issue"] = "on"
    data.update(changes)
    return data


# --- the approval chain and auto-issue belong to the Dean -----------------------------------------------

def test_the_dean_changes_the_chain_and_auto_issue_and_nothing_else(desk, dean, client):
    stype = desk["bonafide"]
    two_step = ApprovalPolicy.objects.get(key="certificate-dean")
    client.force_login(dean)
    client.post(reverse("services:type_edit", args=[stype.pk]), type_post(stype, name="Renamed by the Dean", approval_policy=str(two_step.pk), auto_issue="on"))
    stype.refresh_from_db()
    assert stype.approval_policy == two_step and stype.auto_issue is True
    assert stype.name == "Bonafide certificate"  # the Dean cannot change the rest
    event = AuditEvent.objects.filter(object_type="services.ServiceType", object_id=str(stype.pk), action="update").latest("at")
    assert event.changes["before"]["auto_issue"] == "False" and event.changes["after"]["auto_issue"] == "True"
    assert "name" not in event.changes["after"]


def test_office_staff_change_everything_else_but_not_the_chain_or_auto_issue(desk, office, client):
    stype = desk["bonafide"]
    chain = stype.approval_policy_id
    client.force_login(office)
    client.post(reverse("services:type_edit", args=[stype.pk]), type_post(stype, name="Bonafide letter", target_days=4, approval_policy="", auto_issue="on"))
    stype.refresh_from_db()
    assert stype.name == "Bonafide letter" and stype.target_days == 4
    assert stype.approval_policy_id == chain and stype.auto_issue is False


def test_a_new_kind_of_request_made_by_office_staff_starts_with_a_human_step(desk, office, client):
    certificate = ApprovalPolicy.objects.get(key="certificate")
    client.force_login(office)
    client.post(reverse("services:types"), type_post(desk["bonafide"], name="Transcript letter", key="transcript-letter", approval_policy="", auto_issue="on",
                                                    template="", purposes_text="Admission abroad"))
    made = ServiceType.objects.get(key="transcript-letter")
    assert made.approval_policy == certificate and made.auto_issue is False


def test_the_dean_cannot_add_a_kind_of_request_or_edit_letters_or_print_cards(desk, dean, client):
    template = DocumentTemplate.objects.get(key="bonafide")
    client.force_login(dean)
    assert client.get(reverse("services:types"), {"new": 1}).status_code == 403
    assert client.post(reverse("services:types"), type_post(desk["bonafide"], key="x", name="X")).status_code == 403
    assert client.get(reverse("services:template", args=[template.pk])).status_code == 403
    assert client.get(reverse("services:cards")).status_code == 403
    assert client.get(reverse("services:queue")).status_code == 200  # the Dean reads the queue
    assert client.get(reverse("services:types")).status_code == 200


def test_office_staff_edit_letter_templates(desk, office, client):
    template = DocumentTemplate.objects.get(key="bonafide")
    client.force_login(office)
    assert client.get(reverse("services:template", args=[template.pk])).status_code == 200


def test_the_super_admin_opens_none_of_the_service_desk_office_pages(desk, issued, admin, client):
    template = DocumentTemplate.objects.get(key="bonafide")
    client.force_login(admin)
    for name in OFFICE_PAGES:
        assert client.get(reverse(name)).status_code == 403, name
    assert client.get(reverse("services:template", args=[template.pk])).status_code == 403
    assert client.get(reverse("services:office_request", args=[issued.request_id])).status_code == 403
    assert client.get(reverse("services:student_requests", args=[issued.student_id])).status_code == 403
    assert client.post(reverse("services:decide", args=[issued.request_id]), {"decision": "approve"}).status_code == 403


def test_only_the_dean_can_decide_the_dean_step(desk, student, office, dean, clerk2, client):
    req = services.submit_request(student, desk["character"], "Employment", {}, student.user)
    approvals.decide(office, req, "approve")
    client.force_login(clerk2)
    assert client.post(reverse("services:decide", args=[req.pk]), {"decision": "approve"}).status_code == 302
    req.refresh_from_db()
    assert req.status != "ready_to_collect"  # the office step is done; a second clerk cannot stand in for the Dean
    client.force_login(dean)
    client.post(reverse("services:decide", args=[req.pk]), {"decision": "approve"})
    req.refresh_from_db()
    assert req.status == "ready_to_collect"


# --- the issuer is never the requester ---------------------------------------------------------------------

def test_a_member_of_the_office_cannot_approve_or_issue_their_own_request(desk, student, clerk2, make_user):
    student.user.role_assignments.create(role_id="office_staff")  # the student is also office staff
    student.user.clear_role_cache()
    req = services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)
    assert approvals.can_act(student.user, req) is False
    assert approvals.can_act(clerk2, req) is True
    approvals.decide(clerk2, req, "approve")
    req.refresh_from_db()
    assert req.status == "issued" and IssuedDocument.objects.get(request=req).issued_by == clerk2


def test_issuing_by_hand_is_refused_for_the_person_the_document_is_for(desk, student, clerk2, monkeypatch, client):
    student.user.role_assignments.create(role_id="office_staff")
    student.user.clear_role_cache()
    req = services.submit_request(student, desk["bonafide"], "Passport application", {}, student.user)

    def no_engine(html):
        raise services.PdfEngineMissing("not yet")

    monkeypatch.setattr(services, "pdf_bytes", no_engine)
    approvals.decide(clerk2, req, "approve")
    req.refresh_from_db()
    assert req.status == "approved"  # approved, but the letter is waiting
    monkeypatch.setattr(services, "pdf_bytes", lambda html: b"%PDF-1.4 test")
    with pytest.raises(PermissionDenied):
        services.issue_document(req, student.user)
    client.force_login(student.user)
    assert client.post(reverse("services:office_request", args=[req.pk]), {"action": "issue"}).status_code == 403
    assert not IssuedDocument.objects.filter(request=req).exists()
    client.force_login(clerk2)
    client.post(reverse("services:office_request", args=[req.pk]), {"action": "issue"})
    assert IssuedDocument.objects.get(request=req).issued_by == clerk2


def test_a_kind_of_request_that_issues_at_once_names_no_issuer(desk, student):
    stype = desk["bonafide"]
    ServiceType.objects.filter(pk=stype.pk).update(auto_issue=True)
    stype.refresh_from_db()
    req = services.submit_request(student, stype, "Passport application", {}, student.user)
    assert req.status == "issued" and IssuedDocument.objects.get(request=req).issued_by is None


# --- withdrawing a document -----------------------------------------------------------------------------------

def test_withdrawing_needs_a_reason_and_office_staff(issued, office, dean, admin):
    for person in (dean, admin):
        with pytest.raises(PermissionDenied):
            services.revoke(issued, "Wrong date of birth", person)
    with pytest.raises(services.DeskProblem):
        services.revoke(issued, "   ", office)
    issued.refresh_from_db()
    assert issued.revoked_at is None
    services.revoke(issued, "Issued with a wrong date of birth", office)
    issued.refresh_from_db()
    assert issued.revoked_at and issued.revoke_reason == "Issued with a wrong date of birth"
    event = AuditEvent.objects.filter(object_type="services.IssuedDocument", object_id=str(issued.pk), action="update").latest("at")
    assert event.changes["after"]["revoked"] is True and event.changes["after"]["reason"] == "Issued with a wrong date of birth"
    with pytest.raises(services.DeskProblem):
        services.revoke(issued, "Again", office)


def test_the_withdrawal_reason_stays_inside_the_office(issued, office, dean, student, client):
    services.revoke(issued, "Issued with a wrong date of birth", office)
    public = client.get(f"/verify/{issued.verify_token}/").content.decode()
    assert "Withdrawn" in public and "wrong date of birth" not in public and "Asha Rao" not in public
    assert issued.revoked_at.strftime("%Y") in public
    client.force_login(student.user)
    assert "wrong date of birth" not in client.get(reverse("services:request", args=[issued.request_id])).content.decode()
    client.force_login(office)
    assert "wrong date of birth" in client.get(reverse("services:office_request", args=[issued.request_id])).content.decode()
    client.force_login(dean)
    assert "wrong date of birth" in client.get(reverse("services:office_request", args=[issued.request_id])).content.decode()


def test_the_revoke_button_is_refused_for_the_dean_on_the_page(issued, dean, client):
    client.force_login(dean)
    assert client.post(reverse("services:office_request", args=[issued.request_id]), {"action": "revoke", "reason": "x"}).status_code == 403
    issued.refresh_from_db()
    assert issued.revoked_at is None


# --- /verify/ needs the code, not only the serial --------------------------------------------------------

def test_a_serial_number_alone_shows_nothing_about_anyone(issued, client):
    page = client.get("/verify/", {"serial": issued.serial_no}).content.decode()
    assert "The serial number is not enough" in page
    assert "Asha Rao" not in page and "Genuine" not in page and issued.title not in page


def test_a_wrong_code_or_a_wrong_serial_shows_the_same_plain_message(issued, client):
    for params in ({"serial": issued.serial_no, "code": "not-the-code-at-all"}, {"serial": "FCB/BON/1999-00/0001", "code": issued.verify_token}):
        page = client.get("/verify/", params).content.decode()
        assert "No document matches" in page and "Asha Rao" not in page


def test_the_serial_and_the_code_together_show_the_document(issued, client):
    page = client.get("/verify/", {"serial": issued.serial_no, "code": issued.verify_token}).content.decode()
    assert "Genuine and valid" in page and "Asha Rao" in page
    link = f"https://example.test/verify/{issued.verify_token}/"  # a visitor may paste the whole link
    assert "Genuine and valid" in client.get("/verify/", {"serial": issued.serial_no.lower(), "code": link}).content.decode()


def test_the_qr_link_alone_is_enough_and_a_wrong_token_is_a_404(issued, client):
    assert "Genuine and valid" in client.get(f"/verify/{issued.verify_token}/").content.decode()
    assert client.get("/verify/AAAAAAAAAAAAAAAA/").status_code == 404


def test_a_withdrawn_document_shows_only_that_it_was_withdrawn_and_when(issued, office):
    services.revoke(issued, "Wrong details", office)
    facts = verification.public_facts(issued)
    assert set(facts) == {"state", "title", "serial_no", "withdrawn_on"} and facts["state"] == "withdrawn"


def test_clean_code_takes_a_token_or_a_link_and_nothing_else():
    assert verification.clean_code("abcDEF123_-xyz") == "abcDEF123_-xyz"
    assert verification.clean_code("https://x.example/verify/abcDEF123_-xyz/?a=1") == "abcDEF123_-xyz"
    assert verification.clean_code("short") == "" and verification.clean_code("a b c d e f g h i j") == "" and verification.clean_code("") == ""
