"""People rules: bulk import of admitted students, status changes, linking a faculty record to a sign-in account.
The faculty import, the record of each import and the sign-in links for an import are in `onboarding.py`.

Only office staff import students and change a student's status (PermissionDenied for anyone else; `by=None` is a seed or a server command).
The office never takes over or relinks a teacher's login: a record that already has an account keeps it, and an invite links only an
account that is free (see `link_faculty_account`). Who may see what is `rules.py`.
"""
import csv
import io

from django.core.exceptions import PermissionDenied
from django.db import transaction

from core import audit
from core.files import sniff
from core.models import EmailChange, User
from core.roles import PRIVILEGED_ROLES, SENSITIVE_ROLES
from core.services import assign_role, can_grant, get_or_create_user, send_invite
from core.signin_guard import mask_email
from modules.academics.models import Batch, Programme, Section

from . import rules
from .models import Faculty, ImportRun, Staff, Student, StudentStatusHistory

class LinkProblem(Exception):
    """A readable reason a faculty record cannot be linked to an account."""


def _require_office_staff(by):
    if by is not None and not by.has_role("office_staff"):
        raise PermissionDenied("Only the office changes student records.")


IMPORT_COLUMNS = ["name", "email", "programme", "batch", "section", "enrolment_no", "exam_roll_no", "phone", "date_of_birth"]  # date_of_birth is optional
MAX_IMPORT_ROWS = 5000  # one file; a bigger list is uploaded in parts, one after the other


def _limited(rows):
    if len(rows) > MAX_IMPORT_ROWS:
        raise ValueError(f"This file has {len(rows)} rows. Upload at most {MAX_IMPORT_ROWS} at a time: split it and upload the parts one after the other.")
    return rows


def read_rows(upload):
    """Rows (dicts) from an uploaded CSV or Excel file. Headers are matched case-insensitively. The kind is read from the
    file's own bytes (core.files.sniff), not from its name; the form has already checked it with upload_problem."""
    if sniff(upload).kind == "xlsx":
        from openpyxl import load_workbook

        try:
            sheet = load_workbook(upload, read_only=True, data_only=True).active
            values = list(sheet.iter_rows(values_only=True))
        except Exception as error:  # noqa: BLE001 - openpyxl raises many kinds of error for a damaged workbook
            raise ValueError("That Excel file could not be read. Save it again as .xlsx or as CSV and upload it again.") from error
        if not values:
            return []
        headers = [str(h or "").strip().lower() for h in values[0]]
        return _limited([{headers[i]: ("" if v is None else str(v).strip()) for i, v in enumerate(row) if i < len(headers)} for row in values[1:] if any(row)])
    raw = upload.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")  # a CSV saved by Excel on Windows
    reader = csv.DictReader(io.StringIO(text))
    return _limited([{(k or "").strip().lower(): (v or "").strip() for k, v in row.items() if isinstance(v, str) or v is None} for row in reader])


def _protected_account(email):
    """A reason this email cannot be imported as a student: it belongs to a teacher, a staff member or an account with a sensitive or
    privileged role. An import would otherwise hand that account a student record and the student role. Empty text when it is fine."""
    from core.models import User

    user = User.objects.filter(email__iexact=email).first()
    if user is None:
        return ""
    if Faculty.objects.filter(user=user).exists() or Staff.objects.filter(user=user).exists():
        return "This email belongs to a faculty or staff account. It cannot be imported as a student."
    if user.role_keys & (SENSITIVE_ROLES | PRIVILEGED_ROLES):  # a Django superuser counts here as a super admin
        return "This email belongs to an account with a staff role. It cannot be imported as a student."
    return ""


def check_rows(rows):
    """Validate import rows. Returns [{"data", "errors", "programme", "batch", "section"}] without saving anything."""
    programmes = {p.code: p for p in Programme.objects.all()}
    programmes.update({p.short_name.lower(): p for p in programmes.values()})
    seen = set()
    checked = []
    for number, row in enumerate(rows, start=2):
        errors = []
        name, email = row.get("name", ""), row.get("email", "").lower()
        if not name:
            errors.append("Name is missing.")
        if not email or "@" not in email:
            errors.append("A valid email is needed.")
        elif email in seen:
            errors.append("This email appears twice in the file.")
        seen.add(email)
        programme = programmes.get((row.get("programme") or "").lower())
        batch = section = None
        if programme is None:
            errors.append(f"Unknown programme “{row.get('programme', '')}”. Use a code such as mba-ba or mcom.")
        else:
            batch = Batch.objects.filter(programme=programme, label=row.get("batch", "")).first()
            if batch is None:
                errors.append(f"No batch “{row.get('batch', '')}” in {programme.short_name}.")
            else:
                section = Section.objects.filter(batch=batch, label=row.get("section", "")).first()
                if section is None:
                    errors.append(f"No section “{row.get('section', '')}” in {batch}.")
        taken = _protected_account(email) if email and "@" in email else ""
        if taken:
            errors.append(taken)
        born = None
        if row.get("date_of_birth"):  # optional: the one source of a date of birth is the student record
            try:
                born = rules.parse_birth_date(row["date_of_birth"])
            except ValueError:
                errors.append("Date of birth is not a date. Write it as 2001-05-14 or 14/05/2001, or leave it empty.")
            else:
                if not rules.plausible_birth_date(born):
                    errors.append("Date of birth cannot be in the future or more than 100 years ago.")
                    born = None
        note = "Already on record: will be updated." if email and Student.objects.filter(email=email).exists() else ""
        checked.append({"line": number, "data": row, "errors": errors, "note": note, "programme": programme, "batch": batch, "section": section,
                        "date_of_birth": born})
    return checked


@transaction.atomic
def commit_import(checked, send_invites=False, by=None):
    """Create or update students from checked rows that have no errors, in one transaction. Returns the `ImportRun` that remembers them.

    Office staff only (PermissionDenied). Each student gets an account, the student role (through `assign_role`, with `by`) and a
    record. A row whose email turned into a staff account since the check is skipped, never imported (`skipped_count`). With
    `send_invites`, a sign-in link is asked for each person who has not set a password; the links are sent in the background
    (`core.invitations`), never in this request. Writes one audit entry for the import; every new account and role has its own.
    """
    _require_office_staff(by)
    run = ImportRun.objects.create(kind="students", by=by)
    users = []
    for row in checked:
        if row["errors"]:
            continue
        data = row["data"]
        if _protected_account(data["email"].lower()):
            run.skipped_count += 1
            continue
        first, _, last = data["name"].partition(" ")
        user, _ = get_or_create_user(data["email"], first, last, data.get("phone", ""))
        defaults = {
            "student_type_id": row["programme"].student_type_id, "programme": row["programme"], "batch": row["batch"],
            "section": row["section"], "full_name": data["name"], "email": data["email"].lower(), "phone": data.get("phone", ""),
            "du_enrolment_no": data.get("enrolment_no", ""), "exam_roll_no": data.get("exam_roll_no", ""),
            "status": "active", "locked_by_office": True,
        }
        if row.get("date_of_birth"):  # an empty column never wipes a date already on the record
            defaults["date_of_birth"] = row["date_of_birth"]
        student, is_new = Student.objects.update_or_create(user=user, defaults=defaults)
        assign_role(user, "student", by=by)
        users.append(user)
        run.created_count += is_new
        run.updated_count += not is_new
    run.save(update_fields=["created_count", "updated_count", "skipped_count", "updated_at"])
    run.users.add(*users)
    audit.log("create", run, summary=f"Imported students: {run.created_count} new, {run.updated_count} updated", actor=by,
              changes=audit.diff({}, {"new": run.created_count, "updated": run.updated_count, "skipped": run.skipped_count}))
    if send_invites:
        invite_run(run, by)
    return run


def invite_run(run, by):
    """Ask for a sign-in link for everyone in an import who has not set a password yet. Returns the counts of `queue_invitations`.

    Nothing is sent now: the scheduled job sends them a few at a time. Office staff only (PermissionDenied). Someone who has set a
    password, or whose account is switched off, is left out and counted."""
    _require_office_staff(by)
    from core.invitations import queue_invitations
    from core.templatetags.core_tags import fulldate

    return queue_invitations(run.users.all(), by, source=f"{run.get_kind_display()} import of {fulldate(run.created_at)}")


def commit_rows(checked, send_invites=False, by=None):
    """Create or update students from checked rows (see `commit_import`). Returns (created, updated). Office staff only."""
    run = commit_import(checked, send_invites, by)
    return run.created_count, run.updated_count


def change_status(student, to_status, reason, by=None):
    """Record a status change (active, on leave, withdrawn, graduated) with its reason. Office staff only (PermissionDenied)."""
    _require_office_staff(by)
    if to_status == student.status:
        return student
    StudentStatusHistory.objects.create(student=student, from_status=student.status, to_status=to_status, reason=reason, changed_by=by)
    old = student.status
    student.status = to_status
    student.save(update_fields=["status", "updated_at"])
    audit.log("update", student, summary=f"{student} status {old} to {to_status}", actor=by,
              changes={"before": {"status": old}, "after": {"status": to_status, "reason_given": bool(reason)}})  # the reason is kept on the history row, where anonymising scrubs it
    return student


def template_csv():
    return ",".join(IMPORT_COLUMNS) + "\nAsha Rao,asha.rao@example.com,mba-ba,2026-28,,DU2026MBABA001,26010001,9800000000,2001-05-14\n"


def link_refusal(user, by):
    """The readable reason this existing account may not be linked to a faculty record by `by`, or "" when it may.

    Refused: the person's own account, an account that is switched off, one already linked to a faculty or staff record, and one that
    holds a sensitive or privileged role (or is a Django superuser). Those are managed by the Dean and the platform admin, not here.
    """
    if by is not None and user.pk == by.pk:
        return "You cannot link your own account to a record."
    if not user.is_active:
        return "That account is switched off."
    if Faculty.objects.filter(user=user).exists():
        return "That account is already linked to a faculty record."
    if Staff.objects.filter(user=user).exists():
        return "That account is already linked to a staff record."
    if user.role_keys & (SENSITIVE_ROLES | PRIVILEGED_ROLES):  # a Django superuser counts here as a super admin
        return "That account holds a staff role (programme coordinator, office or similar). It cannot be linked to a teacher record from here."
    return ""


@transaction.atomic
def link_faculty_account(person, by):
    """Give a faculty record a sign-in account and the faculty role. Returns (user, account_was_created).

    Only a record with no account yet can be linked: the office never relinks a teacher's login. With no account for the record's
    email, one is created and the person is emailed a link to choose a password. With an account already on that email, it is linked only
    when `link_refusal` says it is free. The faculty role goes through `core.services.assign_role`, and `can_grant` must allow it
    (office staff and the Dean give ordinary roles; the platform admin invites in Settings, not from a faculty record). Raises PermissionDenied for anyone who may not invite, and LinkProblem with a plain
    reason otherwise. Writes the audit log with the old and new link.
    """
    if by is None or not by.has_role("office_staff", "dean") or not can_grant(by, "faculty"):
        raise PermissionDenied("Only office staff and the Dean invite faculty from a faculty record.")
    if person.user_id:
        raise LinkProblem("This record already has a sign-in account. The office cannot change the account of a teacher.")
    email = (person.email or "").strip().lower()
    if not email:
        raise LinkProblem("Add an email address first.")
    from core.models import User

    existing = User.objects.filter(email__iexact=email).first()
    if existing is not None:
        reason = link_refusal(existing, by)
        if reason:
            raise LinkProblem(reason)
        if not can_grant(by, "faculty", existing):
            raise PermissionDenied("You may not give this account the faculty role.")
    first, _, last = person.full_name.partition(" ")
    user, created = (existing, False) if existing is not None else get_or_create_user(email, first, last)
    person.user = user
    person.save(update_fields=["user", "updated_at"])
    assign_role(user, "faculty", by=by)
    audit.log("update", person, summary=f"{person} linked to the account {user.email}", actor=by,
              changes={"before": {"account": ""}, "after": {"account": user.email, "account_created": created}})
    if created or not user.has_usable_password():
        send_invite(user)
    return user, created


def follow_sign_in_email(user_id):
    """The sign-in email of an account changed: keep the student, faculty or staff record linked to it in step. Returns how many records changed.

    Inputs: `user_id`, the payload of the event `account.email_changed` (core publishes it after the new address confirmed the change).
    The old addresses come from the confirmed changes of that account (`core.models.EmailChange`), so the event needs no more than the id.
    A linked record that still holds an old sign-in address (capital letters do not matter) gets the account's current email. A record
    that holds any other address was set on purpose and is left alone. Each change writes an audit entry with the old and new address
    (the summary shows them masked), made in the name of the person whose email it is. Nothing is deleted.
    Errors: none; an unknown account or a change that was never confirmed changes nothing. Safe to run twice: after the first run no
    record holds an old address.
    """
    user = User.objects.filter(pk=user_id).first()
    if user is None:
        return 0
    old = {change.old_email.strip().lower() for change in EmailChange.objects.filter(user=user, status="confirmed")}
    old.discard(user.email.strip().lower())
    changed = 0
    for model, label in ((Student, "student"), (Faculty, "faculty"), (Staff, "staff")):
        for record in model.objects.filter(user=user):
            if record.email.strip().lower() not in old:
                continue
            before, record.email = record.email, user.email
            record.save(update_fields=["email", "updated_at"])
            audit.log("update", record, actor=user, summary=f"The {label} record's email followed the sign-in email, {mask_email(before)} to {mask_email(user.email)}",
                      changes=audit.diff({"email": before}, {"email": user.email}))
            changed += 1
    return changed
