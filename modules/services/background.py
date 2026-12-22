"""Letters and card sheets made in the background, so approving a request or printing a class never holds a web request for a PDF.

The flow for a letter, top to bottom:
1. The last approver says yes (`services.on_approved`). With `FCB_ASYNC_TASKS` on, the request becomes "issuing" and the person who approved is
   remembered as the issuer (`services.start_issue`). The student's page says "Your document is being prepared" and refreshes by itself.
2. The worker (`manage.py run_worker`) calls `issue_pending`. Each "issuing" request is locked (`select_for_update(skip_locked=True)`), and
   `services.issue_document` renders, numbers and stores the PDF and publishes `document.issued`, exactly as when it is done inside the request.
3. A reason that will not pass by itself (the PDF engine is missing, the letter template is not allowed) sends the request back to "approved"
   with the reason written on it, which the office page shows next to the Issue button: nothing waits for ever. A failure that may pass (the
   disk was full, the database blinked) is tried again after 30 seconds, up to `DOCUMENT_MAX_ATTEMPTS` tries, then it goes back the same way.

A sheet of ID cards works the same way with a `CardSheet` row: the office asks, the worker makes the PDF and stores it, the office opens it from
the cards page. Replacement requests are "issuing" while their sheet is made and "ready to collect" after; if the sheet fails they go back to
"approved", so the replacement list shows them again.

Without a worker (`FCB_ASYNC_TASKS` off: a laptop, the tests, the Windows app) none of this queueing happens: the PDF is made inside the call.
Nothing here deletes anything.
"""
import datetime
import logging

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.models import StoredFile
from core.pdf import PdfEngineMissing
from modules.people.models import Student

from . import services
from .letters import LetterProblem
from .models import CardSheet, ServiceRequest

logger = logging.getLogger("fcb.services.background")
RETRY_AFTER = datetime.timedelta(seconds=30)  # a letter whose last try failed for a reason that may pass waits this long
CANNOT_PASS_BY_ITSELF = (PdfEngineMissing, LetterProblem, PermissionDenied)  # the office has to fix something first


def max_attempts():
    """Tries for one letter or card sheet before it goes back to the office (`DOCUMENT_MAX_ATTEMPTS`, 3 unless changed)."""
    return max(1, int(settings.FCB.get("DOCUMENT_MAX_ATTEMPTS", 3)))


def waiting():
    """{"letters": how many are being prepared, "sheets": how many card sheets are waiting}, for the office page."""
    return {"letters": ServiceRequest.objects.filter(status="issuing").count(), "sheets": CardSheet.objects.filter(status="queued").count()}


# --- letters -------------------------------------------------------------------------------------------------------

def _give_back(req, reason):
    """Return an "issuing" request to "approved" with the reason, so the office sees it and presses Issue once the cause is fixed."""
    req.status, req.issue_error = "approved", str(reason)[:255]
    req.save(update_fields=["status", "issue_error", "updated_at"])
    logger.warning("Request %s went back to the office: %s", req.ref_no, req.issue_error)


def issue_one(req):
    """Make the letter for one locked "issuing" request. Returns "issued" or "given_back" or "retry". Never raises."""
    req.issue_attempts += 1
    try:
        with transaction.atomic():  # a savepoint: a half-made letter (a serial number taken, a file stored) is undone if the PDF fails
            services.issue_document(req, req.issuer)
        return "issued"
    except CANNOT_PASS_BY_ITSELF as problem:
        _give_back(req, problem)
        return "given_back"
    except Exception as error:  # noqa: BLE001 - one letter must not stop the others
        logger.exception("Letter for request %s failed (try %s)", req.ref_no, req.issue_attempts)
        if req.issue_attempts >= max_attempts():
            _give_back(req, f"The letter could not be made after {req.issue_attempts} tries ({type(error).__name__}).")
            return "given_back"
        req.issue_error = f"Try {req.issue_attempts} failed ({type(error).__name__}). It will be tried again."
        req.save(update_fields=["issue_attempts", "issue_error", "updated_at"])
        return "retry"


def issue_pending(limit=10):
    """Worker task: make the letters of up to `limit` "issuing" requests, oldest approval first. Returns how many it handled.

    Each request is locked while it is made, so two workers never make the same letter, and handled in its own transaction."""
    now = timezone.now()
    ids = list(ServiceRequest.objects.filter(status="issuing").filter(Q(issue_attempts=0) | Q(updated_at__lte=now - RETRY_AFTER))
               .order_by("decided_at", "created_at").values_list("pk", flat=True)[:limit])
    handled = 0
    for pk in ids:
        with transaction.atomic():
            # of=("self",): lock only the request row (PostgreSQL cannot lock the nullable side of the join to the issuer)
            req = (ServiceRequest.objects.select_for_update(skip_locked=True, of=("self",)).select_related("service_type", "student", "issuer")
                   .filter(pk=pk, status="issuing").first())
            if req is not None:
                issue_one(req)
                handled += 1
    return handled


# --- card sheets ---------------------------------------------------------------------------------------------------

def queue_card_sheet(kind, by, student_ids=(), requests=()):
    """Ask for a print file of cards. `kind` is "print" (cards for `student_ids`) or "replacements" (the approved replacement `requests`).

    The replacement requests become "issuing" now, so the replacement list stops showing them. Returns the `CardSheet` (waiting). The worker
    makes the file (`process_card_sheets`)."""
    selection = {"student_ids": [str(pk) for pk in student_ids], "request_ids": [str(r.pk) for r in requests]}
    with transaction.atomic():
        sheet = CardSheet.objects.create(kind=kind, requested_by=by, selection=selection)
        for req in requests:
            req.status = "issuing"
            req.save(update_fields=["status", "updated_at"])
    return sheet


def _students_of(sheet):
    ids = sheet.selection.get("student_ids", [])
    return list(Student.objects.filter(pk__in=ids).select_related("programme", "batch", "section").order_by("full_name"))


def build_sheet(sheet):
    """Make and store the PDF of one sheet: the same cards, serial numbers and withdrawals as printing inside the request, then a private file."""
    actor = sheet.requested_by
    if sheet.kind == "replacements":
        requests = list(ServiceRequest.objects.filter(pk__in=sheet.selection.get("request_ids", []), status="issuing")
                        .select_related("student__batch__programme", "student__programme", "student__user"))
        data, count, name = services.print_replacements(requests, actor), len(requests), "replacement-id-cards"
    else:
        students = _students_of(sheet)
        data, count, name = services.id_cards_pdf(students, actor), len(students), "id-cards"
    # No owner: the sheet holds many students' cards, not data of the person who asked, and an owner would keep the right to open it (and list it in
    # their own download) after their office role ended. Office staff open it through the rule in handlers.py; `sheets.seal_sheets_of` seals it.
    stored = StoredFile.from_upload(SimpleUploadedFile(f"{name}-{timezone.localdate():%Y-%m-%d}.pdf", data, content_type="application/pdf"), owner=None)
    sheet.file, sheet.cards, sheet.status, sheet.finished_at, sheet.last_error = stored, count, "done", timezone.now(), ""


def _fail_sheet(sheet, reason):
    """The sheet cannot be made: keep the reason and give its replacement requests back to the office (status "approved")."""
    sheet.status, sheet.last_error, sheet.finished_at = "failed", str(reason)[:255], timezone.now()
    ServiceRequest.objects.filter(pk__in=sheet.selection.get("request_ids", []), status="issuing").update(status="approved", updated_at=timezone.now())


def process_card_sheets(limit=2):
    """Worker task: make up to `limit` waiting card sheets, oldest first. Returns how many it handled.

    A sheet is locked while it is made. The PDF engine missing fails it at once (the office asks again after it is fixed); another failure is
    tried again, up to `DOCUMENT_MAX_ATTEMPTS` tries."""
    now = timezone.now()
    ids = list(CardSheet.objects.filter(status="queued").filter(Q(attempts=0) | Q(updated_at__lte=now - RETRY_AFTER))
               .order_by("created_at").values_list("pk", flat=True)[:limit])
    handled = 0
    for pk in ids:
        with transaction.atomic():
            sheet = CardSheet.objects.select_for_update(skip_locked=True, of=("self",)).select_related("requested_by").filter(pk=pk, status="queued").first()
            if sheet is None:
                continue
            handled += 1
            sheet.attempts += 1
            try:
                with transaction.atomic():  # a savepoint: serial numbers, withdrawn cards and notices are undone if the PDF fails
                    build_sheet(sheet)
            except PdfEngineMissing as problem:
                _fail_sheet(sheet, problem)
            except Exception as error:  # noqa: BLE001 - one sheet must not stop the others
                logger.exception("Card sheet %s failed (try %s)", sheet.pk, sheet.attempts)
                sheet.last_error = f"{type(error).__name__}: {error}"[:255]
                if sheet.attempts >= max_attempts():
                    _fail_sheet(sheet, f"The sheet could not be made after {sheet.attempts} tries ({type(error).__name__}).")
            sheet.save()
    return handled


def tasks():
    """The functions the worker runs (the module's `background_tasks`)."""
    return [issue_pending, process_card_sheets]
