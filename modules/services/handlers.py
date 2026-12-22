"""Reactions to events (see core/events.py), and who may open an issued document (core/files.py).

"service.approved" for a library card request: the card is created at once, so the
office only hands it over. No one types the card number by hand.

"ethics.cleared" (from the grievance module): a student whose study is cleared gets a numbered
clearance letter with a QR code, from the "ethics-clearance" template the office can edit.
"""
from core import events, files


@files.access_rule
def office_and_dean_open_issued_documents(user, stored_file):
    """The PDF of an issued letter or card: the student it was issued to (the owner), office staff and the Dean. Nobody else, the
    platform admin included. Returns the issued document, so the audit row names its serial number."""
    if not user.has_role("office_staff", "dean"):
        return False
    from .models import IssuedDocument

    return IssuedDocument.objects.filter(file=stored_file).first() or False


@files.access_rule
def office_staff_open_card_sheets(user, stored_file):
    """The print file of ID cards (made by the worker, with no owner): any office staff member opens it, to print it. Nobody else,
    not the Dean and not the platform admin. Returns the sheet, so the audit row says a card sheet was opened."""
    if not user.has_role("office_staff"):
        return False
    from .models import CardSheet

    return CardSheet.objects.filter(file=stored_file).first() or False


@events.subscribe("service.approved")
def issue_library_card_on_approval(request_id, type_key, **_):
    if type_key != "library-card":
        return
    from . import services
    from .models import ServiceRequest

    req = ServiceRequest.objects.select_related("student__batch__programme").filter(pk=request_id).first()
    if req is None:
        return
    replace_as = {"Lost card": "lost", "Renewal": "expired"}.get(req.purpose)
    card = services.issue_library_card(req.student, replace_as=replace_as)
    req.details = {**req.details, "card_no": card.card_no}
    req.status = "ready_to_collect"
    req.save(update_fields=["details", "status", "updated_at"])


@events.subscribe("ethics.cleared")
def ethics_clearance_letter(applicant_user_id=None, ref_no="", title="", decided_by_id=None, **_):
    from core.models import User
    from modules.people.models import Student

    from . import services
    from .models import DocumentTemplate

    student = Student.objects.select_related("batch", "programme").filter(user_id=applicant_user_id).first()
    template = DocumentTemplate.objects.filter(key="ethics-clearance", is_active=True).first()
    if student is None or template is None:
        return
    services.issue_letter(student, template, "Research ethics clearance", "FCB/ETH", details={"study_title": title, "ethics_ref": ref_no},
                          actor=User.objects.filter(pk=decided_by_id).first(), validity_days=730)
