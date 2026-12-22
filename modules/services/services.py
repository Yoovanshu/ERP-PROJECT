"""Service Desk rules: who can ask for what, the request lifecycle, and issuing
documents as PDFs with a serial number and a QR code anyone can check.

Events: "service.requested" (request_id), "service.approved" (request_id, type_key),
"document.issued" (document_id, student_id).

Making a PDF is slow, so with `FCB_ASYNC_TASKS` on (production) approving a request only marks it "issuing" and the worker makes the letter
(`modules/services/background.py`); with it off (a laptop, the tests) the letter is made inside the call, as it always was.
"""
import base64
import datetime
import logging
import secrets

import segno
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from core import approvals, audit, brand, events, roles, thumbs
from core.models import StoredFile
from core.notify import notify
from core.pdf import PdfEngineMissing, render_pdf
from core.refs import next_ref

from . import access, letters
from .letters import MERGE_FIELDS, NEUTRAL, ORDINALS, ROMAN, WORDS, LetterProblem, long_date  # noqa: F401 - re-exported: other modules use services.long_date etc.
from .models import IssuedDocument, LibraryCard, SerialCounter, ServiceRequest, ServiceType

SCREEN_PHOTO = 384  # longest side in pixels of the photo on the ID card drawn in the browser; the print file keeps the original

logger = logging.getLogger(__name__)


class DeskProblem(Exception):
    """A readable reason a request cannot go ahead."""


# --- profile access (profiles is optional; everything works without it) -------------------

def profile_values(student):
    try:
        from modules.profiles.selectors import profile_values as read
    except ImportError:
        return {}
    return read(student)


def missing_for(student, service_type):
    """Labels of the profile answers that must be verified before this request is possible."""
    if not service_type.required_field_keys:
        return []
    try:
        from modules.profiles.selectors import missing_verified_keys
    except ImportError:
        return []
    return missing_verified_keys(student, service_type.required_field_keys)


def photo_data_uri(student, size=None):
    """The student's profile photo as a `data:` address, or "" when there is none or it cannot be read.

    With no `size` it is the photo as uploaded, at print quality (letters and the ID card print file need that). With `size` (pixels, the longest
    side) it is a small WebP copy cropped to the ID card's 5 to 6 shape, for the card drawn on screen: the page then carries a few kilobytes
    instead of the whole upload. The small copy is made in memory and never written to the public folder, because the photo is private. If the small
    copy cannot be made, the original is used. A file that is not a picture, and a sealed file (its person was anonymised), give ""."""
    try:
        from modules.profiles.selectors import photo_file
    except ImportError:
        return ""
    stored = photo_file(student)
    if not stored or stored.is_sealed or not (stored.mime or "").startswith("image/"):  # never a sealed file, never a PDF or anything else as a picture
        return ""
    try:
        if size:
            with stored.file.open("rb") as handle:
                small = thumbs.data_uri(handle, size, ratio=(5, 6))
            if small:
                return small
        with stored.file.open("rb") as handle:
            return f"data:{stored.mime or 'image/png'};base64,{base64.b64encode(handle.read()).decode()}"
    except (OSError, ValueError):
        return ""


# --- requests ------------------------------------------------------------------------------

def catalogue_for(student):
    rows = ServiceType.objects.filter(is_active=True).prefetch_related("eligible_types")
    return [t for t in rows if not t.eligible_types.exists() or t.eligible_types.filter(key=student.student_type_id).exists()]


def working_days_from(start, days):
    day = start
    added = 0
    while added < days:
        day += datetime.timedelta(days=1)
        if day.isoweekday() != 7:
            added += 1
    return day


@transaction.atomic
def submit_request(student, service_type, purpose="", details=None, user=None):
    """Open a request. Raises DeskProblem when the student is not eligible or already has one open, or when the kind of request has no
    approval chain with steps (an empty chain never approves by itself). Only a kind of request the Dean has set to "issue at once"
    (`auto_issue`) is issued with no human step. Publishes "service.requested"."""
    if service_type not in catalogue_for(student):
        raise DeskProblem("This request is not available for your programme.")
    missing = missing_for(student, service_type)
    if missing:
        raise DeskProblem("Your profile needs to be verified first. Missing or unverified: " + ", ".join(missing) + ".")
    if ServiceRequest.objects.filter(student=student, service_type=service_type, status__in=ServiceRequest.OPEN).exists():
        raise DeskProblem(f"You already have a {service_type.name.lower()} request in progress.")
    if service_type.purposes and purpose not in service_type.purposes:
        raise DeskProblem("Choose a purpose from the list.")
    req = ServiceRequest(ref_no=next_ref("SR"), service_type=service_type, student=student, purpose=purpose,
                         details=details or {}, due_on=working_days_from(timezone.localdate(), service_type.target_days))
    if service_type.auto_issue:  # the Dean's explicit "issue at once" switch: no human step, whatever the chain holds
        req.approval_policy = service_type.approval_policy
    else:
        try:
            approvals.start(req, policy=service_type.approval_policy)
        except approvals.NoApprovalChain as exc:
            raise DeskProblem(f"{service_type.name} has no approval chain yet, so it cannot be requested. The Dean sets it up under Service types.") from exc
    req.save()
    audit.log("create", req, summary=f"{service_type.name} requested by {student}", actor=user)
    events.publish("service.requested", request_id=str(req.id))
    if service_type.auto_issue:
        on_approved(req, None)  # nobody issued it: the kind of request is set to issue at once (only the Dean sets that), so no issuer is named
    else:
        notify(approvals.approvers_for_current_step(req), f"New request: {service_type.name}", f"{student}, {student.class_label}",
               link=reverse("services:office_request", args=[req.pk]), kind="service")
    return req


def async_enabled():
    """True when a worker makes the PDFs (`FCB_ASYNC_TASKS`); False when they are made inside the call."""
    return bool(getattr(settings, "FCB_ASYNC_TASKS", False))


def start_issue(req, actor=None):
    """Make the letter of an approved request: queue it for the worker (status "issuing", `actor` remembered as the issuer) when background
    work is on, otherwise make it now with `issue_document`. Raises PermissionDenied when `actor` is the student the document is for (whoever asked
    never issues their own), and what `issue_document` raises, but only when it is made now."""
    if actor is not None and req.student.user_id == actor.id:
        raise PermissionDenied("Whoever asked for a document cannot issue it. Another member of the office does.")
    if async_enabled():
        req.status, req.issuer, req.issue_attempts, req.issue_error = "issuing", actor, 0, ""
        req.save(update_fields=["status", "issuer", "issue_attempts", "issue_error", "updated_at"])
        return
    issue_document(req, actor)


def on_approved(req, actor):
    """Last approval: issue the document (now, or in the background) if the type has a template."""
    req.status = "approved"
    req.decided_at = timezone.now()
    req.save(update_fields=["status", "decided_at", "updated_at"])
    events.publish("service.approved", request_id=str(req.id), type_key=req.service_type.key)
    if req.service_type.template_id:
        try:
            start_issue(req, actor)
        except (PdfEngineMissing, LetterProblem) as problem:
            # The approval stands. The letter stays "approved" and the office issues it from the request page once the PDF engine
            # works or the letter template is fixed; that page shows the reason.
            logger.warning("Request %s approved but its letter was not made: %s", req.pk, problem)
            req.issue_error = str(problem)[:255]
            req.save(update_fields=["issue_error", "updated_at"])
    elif req.student.user_id:
        notify([req.student.user], f"{req.service_type.name}: approved", "The office will contact you about the next step.",
               link=reverse("services:request", args=[req.pk]), kind="service")


def on_closed(req, status, actor, comment=""):
    req.status = status
    req.decision_note = comment
    req.decided_at = timezone.now()
    req.save(update_fields=["status", "decision_note", "decided_at", "updated_at"])
    if req.student.user_id:
        words = {"rejected": "not approved", "returned": "sent back to you"}
        notify([req.student.user], f"{req.service_type.name}: {words.get(status, status)}", comment,
               link=reverse("services:request", args=[req.pk]), kind="service")


def cancel(req, user):
    if req.student.user_id != user.id:
        raise DeskProblem("Only the student who asked can cancel this.")
    if req.status not in ("submitted", "in_review", "returned"):
        raise DeskProblem("This request can no longer be cancelled.")
    req.status = "cancelled"
    req.save(update_fields=["status", "updated_at"])
    audit.log("update", req, summary=f"Request cancelled: {req.ref_no}", actor=user)


def mark_collected(req, user):
    """The signed copy or card was handed over. Office staff only (PermissionDenied for anyone else)."""
    access.require_staff(user)
    req.status = "collected"
    req.save(update_fields=["status", "updated_at"])
    audit.log("update", req, summary=f"Collected: {req.ref_no}", actor=user)


def assign(req, user):
    """Take a request. Office staff only (PermissionDenied for anyone else)."""
    access.require_staff(user)
    req.assigned_to = user
    if req.status == "submitted":
        req.status = "in_review"
    req.save(update_fields=["assigned_to", "status", "updated_at"])


# --- documents ----------------------------------------------------------------------------

def academic_year_label(day=None):
    day = day or timezone.localdate()
    start = day.year if day.month >= 7 else day.year - 1
    return f"{start}-{str(start + 1)[2:]}"


def next_serial(prefix, day=None):
    """FCB/BON/2026-27/0142: one sequence per prefix and academic year, never reused."""
    year = academic_year_label(day)
    with transaction.atomic():
        counter, _ = SerialCounter.objects.select_for_update().get_or_create(prefix=prefix, academic_year=year)
        counter.last_number += 1
        counter.save(update_fields=["last_number"])
        return f"{prefix}/{year}/{counter.last_number:04d}"


def verify_url(token):
    return settings.SITE_URL + reverse("services:verify_token", args=[token])


def qr_data_uri(url):
    return segno.make(url, error="m").svg_data_uri(scale=4, dark="#1F1B2D", border=1)


def document_context(student, req=None, serial="", token=""):
    """Everything a letter template can use, as plain values (text, numbers, dates, small dictionaries), never model objects.
    The template editor lists these names for the office (`MERGE_FIELDS`). Profile answers are the unrestricted ones only."""
    today = timezone.localdate()
    profile = profile_values(student)
    gender = str(profile.get("gender") or student.gender or "").lower()
    year = student.batch.year_of_study()
    return {
        "student": letters.student_values(student), "profile": letters.plain(profile), "programme": letters.programme_values(student.programme),
        "batch": letters.batch_values(student.batch), "section": letters.section_values(student.section),
        "year_label": student.batch.stage().lower(), "academic_year": academic_year_label(),
        "year_of_study": ORDINALS.get(year, str(year)), "semester": ROMAN.get(student.batch.current_semester(), ""),
        "dob": long_date(profile.get("date_of_birth") or student.date_of_birth),
        **WORDS.get(gender, NEUTRAL),
        "today": long_date(today), "serial_no": serial, "purpose": req.purpose if req else "",
        "details": letters.plain(req.details) if req else {}, "request": letters.request_values(req),
        "verify_url": verify_url(token) if token else "", "qr": qr_data_uri(verify_url(token)) if token else "",
        "photo": photo_data_uri(student),
    }


def render_document(template, context, for_screen=False):
    """The template's HTML (with merge fields) inside the department letterhead, as a full HTML page.
    The wording is checked and rendered by the closed letter engine from plain values only (see letters.py); the extra
    styling is checked too. `for_screen` writes the fonts into the page (for the live preview); a PDF reads them from the fonts folder.
    Raises LetterProblem, with a reason the office can read, for a template that is not allowed."""
    problems = letters.css_problems(template.css)
    if problems:
        raise LetterProblem("This letter template cannot be used. " + " ".join(problems))
    body = letters.render_body(template.html, context)
    fonts = letters.screen_fonts() if for_screen else {"sans": "instrument-sans.woff2", "display": "bricolage-grotesque.woff2"}  # core/pdf.py base
    page = {"serial_no": context.get("serial_no", ""), "today": context.get("today", ""), "verify_url": context.get("verify_url", ""),
            "qr": context.get("qr", ""), "body": body, "css": template.css, "template": template, "fonts": fonts, "for_screen": for_screen,
            "logo": brand.letterhead_logo()}  # "" when the office has not uploaded one: the shipped mark is drawn
    return render_to_string("services/pdf/letter.html", page)


def pdf_bytes(html):
    """The PDF for a finished HTML page, made by core.pdf with the locked-down loader. Raises PdfEngineMissing if the PDF library
    cannot load (no Pango or GTK on this computer)."""
    return render_pdf(html)


@transaction.atomic
def issue_document(req, actor=None):
    """Render, number and store the document for an approved request. Publishes "document.issued".

    `actor` is who issues it: the last approver, or office staff issuing by hand once a letter that failed is fixed. It is None for
    a kind of request that issues at once. Raises PermissionDenied when `actor` is the student the document is for: whoever asked
    never issues their own document. (The approval engine already stops them from approving it.)
    """
    if actor is not None and req.student.user_id == actor.id:
        raise PermissionDenied("Whoever asked for a document cannot issue it. Another member of the office does.")
    stype = req.service_type
    token = secrets.token_urlsafe(12)
    serial = next_serial(stype.serial_prefix)
    context = document_context(req.student, req, serial, token)
    html = render_document(stype.template, context)
    upload = SimpleUploadedFile(f"{serial.replace('/', '-')}.pdf", pdf_bytes(html), content_type="application/pdf")
    stored = StoredFile.from_upload(upload, owner=req.student.user)
    valid_until = timezone.localdate() + datetime.timedelta(days=stype.validity_days) if stype.validity_days else None
    doc = IssuedDocument.objects.create(
        request=req, service_type=stype, template=stype.template, student=req.student, title=stype.name, serial_no=serial,
        file=stored, verify_token=token, issued_by=actor, valid_until=valid_until,
        snapshot={"name": req.student.full_name, "programme": req.student.programme.name, "batch": req.student.batch.label,
                  "title": stype.name, "purpose": req.purpose, "issued_on": timezone.localdate().isoformat()},
    )
    req.status = "ready_to_collect" if stype.collect_in_person else "issued"
    req.issue_error = ""
    req.save(update_fields=["status", "issue_error", "updated_at"])
    if req.student.user_id:
        text = "A signed copy is ready at the department office." if stype.collect_in_person else "Download it from your requests page."
        notify([req.student.user], f"{stype.name} issued", text, link=reverse("services:request", args=[req.pk]), kind="service")
    audit.log("issue", doc, summary=f"Issued {serial} to {req.student}", actor=actor)
    events.publish("document.issued", document_id=str(doc.id), student_id=str(req.student_id))
    return doc


@transaction.atomic
def issue_letter(student, template, title, serial_prefix, details=None, actor=None, validity_days=None):
    """Issue a numbered letter that no one requested here, because another module decided it
    (a cleared ethics application, say). Same letterhead, serial numbers and QR check as requested
    letters; `details` fills {{ details.<key> }} in the template. Publishes "document.issued"."""
    token = secrets.token_urlsafe(12)
    serial = next_serial(serial_prefix)
    context = document_context(student, None, serial, token)
    context["details"] = letters.plain(details or {})
    html = render_document(template, context)
    upload = SimpleUploadedFile(f"{serial.replace('/', '-')}.pdf", pdf_bytes(html), content_type="application/pdf")
    stored = StoredFile.from_upload(upload, owner=student.user)
    valid_until = timezone.localdate() + datetime.timedelta(days=validity_days) if validity_days else None
    doc = IssuedDocument.objects.create(
        template=template, student=student, title=title, serial_no=serial, file=stored, verify_token=token, issued_by=actor,
        valid_until=valid_until,
        snapshot={"name": student.full_name, "programme": student.programme.name, "batch": student.batch.label, "title": title,
                  "issued_on": timezone.localdate().isoformat()},
    )
    if student.user_id:
        notify([student.user], f"{title} issued", "Download it from Documents.", link=reverse("services:desk"), kind="service")
    audit.log("issue", doc, summary=f"Issued {serial} to {student}", actor=actor)
    events.publish("document.issued", document_id=str(doc.id), student_id=str(student.id))
    return doc


def revoke(doc, reason, user):
    """Withdraw an issued document. The public check then says only that it was withdrawn, and on what date.

    `reason` is required and stays internal: it is shown to office staff and the Dean, and written to the audit log, never on the
    public page. Office staff only when a person does it (`user`); a card replacement passes the person printing it.
    Errors: PermissionDenied; DeskProblem (no reason, a reason over 200 characters, or the document is already withdrawn).
    """
    if user is not None:
        access.require_staff(user, "Only office staff withdraw a document.")
    reason = (reason or "").strip()
    if not reason:
        raise DeskProblem("Write why the document is withdrawn. The reason stays inside the office; the public page shows only the date.")
    if len(reason) > 200:
        raise DeskProblem("Keep the reason to 200 characters.")
    if doc.revoked_at:
        raise DeskProblem("This document is already withdrawn.")
    doc.revoked_at = timezone.now()
    doc.revoke_reason = reason
    doc.save(update_fields=["revoked_at", "revoke_reason", "updated_at"])
    audit.log("update", doc, summary=f"Revoked {doc.serial_no}: {reason}", actor=user,
              changes={"before": {"revoked": False}, "after": {"revoked": True, "revoked_on": doc.revoked_at.date().isoformat(), "reason": reason}})
    return doc


# --- cards -----------------------------------------------------------------------------------

def card_context(student, doc, screen=False):
    """What the ID card front and back templates need. `screen=True` is for the card drawn in the browser (a small photo); the default keeps the
    photo at print quality, which `id_cards_pdf` relies on."""
    values = profile_values(student)
    end_year = student.batch.expected_end_year
    return {"student": student, "doc": doc, "photo": photo_data_uri(student, SCREEN_PHOTO if screen else None), "blood_group": values.get("blood_group", ""),
            "emergency": values.get("emergency_phone", ""), "valid_until": f"30 June {end_year}",
            "qr": qr_data_uri(verify_url(doc.verify_token))}


@transaction.atomic
def id_cards_pdf(students, actor=None, fresh=False):
    """Print-ready A4 sheets of ID cards (fronts, then backs). One IssuedDocument per card.
    A student who already has a valid card gets the same card again, unless `fresh` (a replacement)."""
    stype = ServiceType.objects.filter(key="id-card").first()
    cards = []
    for student in students:
        doc = IssuedDocument.objects.filter(student=student, service_type=stype, revoked_at__isnull=True).first()
        if doc and fresh:
            revoke(doc, "Replaced by a new card", actor)
            doc = None
        if doc is None:
            doc = IssuedDocument.objects.create(
                service_type=stype, student=student, title="Student ID card", serial_no=next_serial(stype.serial_prefix if stype else "FCB/ID"),
                verify_token=secrets.token_urlsafe(12), issued_by=actor, valid_until=datetime.date(student.batch.expected_end_year, 6, 30),
                snapshot={"name": student.full_name, "programme": student.programme.name, "batch": student.batch.label,
                          "title": "Student ID card", "issued_on": timezone.localdate().isoformat()})
        cards.append(card_context(student, doc))
    html = render_to_string("services/pdf/id_cards.html", {"cards": cards})
    audit.log("issue", summary=f"ID cards printed for {len(cards)} students", actor=actor)
    return pdf_bytes(html)


@transaction.atomic
def print_replacements(requests, actor=None):
    """Approved replacement ID card requests -> one PDF of new cards; the old cards stop verifying."""
    data = id_cards_pdf([r.student for r in requests], actor, fresh=True)
    for req in requests:
        req.status = "ready_to_collect"
        req.save(update_fields=["status", "updated_at"])
        if req.student.user_id:
            notify([req.student.user], "Your new ID card is ready", "Collect it from the department office. Your old card no longer verifies.",
                   link=reverse("services:id_card"), kind="service")
    return data


def issue_library_card(student, actor=None, replace_as=None):
    """The student's active library card, creating one if needed. `replace_as` ("lost" or "expired")
    closes the current card first, for a lost card or a renewal."""
    existing = LibraryCard.objects.filter(student=student, status="active").first()
    if existing and replace_as:
        existing.status = replace_as
        existing.save(update_fields=["status", "updated_at"])
        audit.log("update", existing, summary=f"Library card {existing.card_no} marked {replace_as}", actor=actor)
    elif existing:
        return existing
    number = next_ref("FCB-LIB")
    card = LibraryCard.objects.create(student=student, card_no=number, issued_on=timezone.localdate(),
                                      valid_until=datetime.date(student.batch.expected_end_year, 6, 30))
    audit.log("issue", card, summary=f"Library card {number} for {student}", actor=actor)
    return card


def office_users():
    """Active office staff right now (a role that has ended is not included)."""
    return roles.holders("office_staff")
