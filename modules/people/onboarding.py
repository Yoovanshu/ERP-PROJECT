"""Bulk onboarding each year: the faculty import, sign-in links for a batch, and the numbers the "New academic year" page shows.

The faculty import follows the same three steps as the student import (`services.py`), top to bottom:
1. `services.read_rows(upload)` reads the file. The form has already checked it with `core.files.upload_problem`.
2. `check_faculty_rows(rows, by)` checks every row and saves nothing: a missing name, a bad or repeated email, an email that already
   belongs to a student, a staff member, a teacher with an account or an account with a staff role.
3. `commit_faculty_rows(checked, by)` saves the good rows in one transaction. The faculty role goes through `assign_role` with `by`,
   so the tiers hold here too: office staff give ordinary roles only, and a refusal rolls the whole import back.
Both imports write an `ImportRun`, so the office can open the import later and see who has been sent a sign-in link.
Only office staff import (they alone change student, faculty and staff records); the Dean and the super admin invite one person at a time
in Settings, People and roles.
"""
from collections import namedtuple

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils.text import slugify

from core import audit
from core.models import User
from core.services import assign_role, can_grant, get_or_create_user

from .models import Faculty, ImportRun, Staff, Student
from .services import _require_office_staff, invite_run, link_refusal

FACULTY_COLUMNS = ["email", "first_name", "last_name", "designation", "title"]
DESIGNATIONS = {**{key: key for key, _ in Faculty.DESIGNATIONS}, **{label.lower(): key for key, label in Faculty.DESIGNATIONS}}
TITLES = {**{title.lower(): title for title, _ in Faculty.TITLES}, **{title.lower().rstrip("."): title for title, _ in Faculty.TITLES}}
DEFAULT_DESIGNATION = "assistant_professor"
DEFAULT_TITLE = "Dr."

Finding = namedtuple("Finding", "error note action record user")


def faculty_template_csv():
    """The faculty import columns with one example row, as CSV text."""
    return ",".join(FACULTY_COLUMNS) + "\nnisha.verma@example.com,Nisha,Verma,assistant_professor,Dr.\n"


def _normal(row):
    """A row with its headers matched the forgiving way: "First name", "first-name" and "first_name" are the same column."""
    return {key.strip().lower().replace(" ", "_").replace("-", "_"): (value or "").strip() for key, value in row.items() if key}


def _find(email, by):
    """What an import row would do for this email: a `Finding` of (error text, note, action, faculty record, account).

    `action` is "create" (a new record and account), "link" (an existing record with no account gets one), "add_record" (an account
    that exists gets a new record) or "unchanged" (already a teacher with an account: nothing to do). A non-empty `error` means the row is
    refused. Nothing is saved. The same rules decide at the preview and again when the import is confirmed.
    """
    user = User.objects.filter(email__iexact=email).first()
    records = list(Faculty.objects.filter(email__iexact=email)[:2])
    if len(records) > 1:
        return Finding("More than one faculty record has this email. Correct the records in Faculty and staff first.", "", "", None, user)
    record = records[0] if records else None
    if Student.objects.filter(email__iexact=email).exists() or (user is not None and Student.objects.filter(user=user).exists()):
        return Finding("This email belongs to a student. It cannot be imported as faculty.", "", "", record, user)
    if Staff.objects.filter(email__iexact=email).exists() or (user is not None and Staff.objects.filter(user=user).exists()):
        return Finding("This email belongs to a staff member. It cannot be imported as faculty.", "", "", record, user)
    if user is not None:
        linked = Faculty.objects.filter(user=user).first()
        if linked is not None:
            return Finding("", "Already a teacher with an account: nothing to change.", "unchanged", linked, user)
        reason = link_refusal(user, by)
        if reason:
            return Finding(reason, "", "", record, user)
    if record is not None and record.user_id and (user is None or record.user_id != user.pk):
        return Finding("This faculty record already has a different sign-in account. The office cannot change the account of a teacher.", "", "", record, user)
    if record is not None:
        return Finding("", "A faculty record with this email exists: it will be linked to " + ("the account that exists." if user else "a new account."), "link", record, user)
    if user is not None:
        return Finding("", "An account with this email exists: it will get a faculty record and the faculty role.", "add_record", None, user)
    return Finding("", "", "create", None, None)


def check_faculty_rows(rows, by=None):
    """Check faculty import rows and save nothing. Returns [{"line", "data", "errors", "note", "action"}] in file order.

    `data` has the cleaned `email`, `first_name`, `last_name`, `designation` (a key) and `title`. A row with a problem has `errors` (plain
    sentences) and is skipped when the import is confirmed; the others are ready. A blank designation or title takes the usual default,
    and the note says so (the new record is not shown on the public directory until the office lists it).
    """
    seen = set()
    checked = []
    for number, raw in enumerate(rows, start=2):
        row = _normal(raw)
        errors, notes, action = [], [], ""
        first, last, email = row.get("first_name", ""), row.get("last_name", ""), row.get("email", "").lower()
        if not first:
            errors.append("First name is missing.")
        if not email or "@" not in email:
            errors.append("A valid email is needed.")
        elif email in seen:
            errors.append("This email appears twice in the file.")
        designation = DESIGNATIONS.get(row.get("designation", "").lower().replace(" ", "_")) or DESIGNATIONS.get(row.get("designation", "").lower())
        if row.get("designation") and designation is None:
            errors.append(f"Unknown designation “{row['designation']}”. Use one of: " + ", ".join(label for _, label in Faculty.DESIGNATIONS) + ".")
        elif not row.get("designation"):
            designation = DEFAULT_DESIGNATION
            notes.append("No designation given: set to Assistant Professor. Change it in Faculty and staff.")
        title = TITLES.get(row.get("title", "").lower())
        if row.get("title") and title is None:
            errors.append(f"Unknown title “{row['title']}”. Use Prof., Dr., Mr., Ms. or Mrs.")
        elif not row.get("title"):
            title = DEFAULT_TITLE
        if email and "@" in email:
            if email not in seen:
                found = _find(email, by)
                if found.error:
                    errors.append(found.error)
                elif found.note:
                    notes.append(found.note)
                action = found.action
            seen.add(email)
        data = {"email": email, "first_name": first, "last_name": last, "designation": designation, "title": title}
        checked.append({"line": number, "data": data, "errors": errors, "note": " ".join(notes), "action": action})
    return checked


def _unique_slug(name):
    base = slugify(name)[:130] or "faculty"
    slug, n = base, 2
    while Faculty.objects.filter(slug=slug).exists():
        slug, n = f"{base}-{n}", n + 1
    return slug


@transaction.atomic
def commit_faculty_rows(checked, by=None, send_invites=False, role_key="faculty"):
    """Create or link faculty records and accounts from checked rows that have no errors, in one transaction. Returns the `ImportRun`.

    Office staff only (PermissionDenied). `role_key` is the role each person is given (the faculty role): it goes through `assign_role`
    with `by`, and `can_grant` is asked first, so office staff can only ever give an ordinary role here; a sensitive or privileged role
    raises PermissionDenied and nothing is saved. A row is checked again here: one that stopped being importable since the preview is
    skipped (`skipped_count`), and "unchanged" rows are left alone. A new record is not public until the office lists it. Every new
    account, role and record link is audited with before and after, and the import writes one summary entry. With `send_invites` the
    sign-in links are asked for (`core.invitations`) and sent in the background, never in this request.
    """
    _require_office_staff(by)
    if by is not None and not can_grant(by, role_key):
        raise PermissionDenied("You may not give this role in an import.")
    run = ImportRun.objects.create(kind="faculty", by=by)
    users = []
    for row in checked:
        if row["errors"]:
            continue
        data = row["data"]
        found = _find(data["email"], by)
        if found.error:
            run.skipped_count += 1
            continue
        if found.action == "unchanged":
            continue
        name = f"{data['first_name']} {data['last_name']}".strip()
        user, created = get_or_create_user(data["email"], data["first_name"], data["last_name"])
        record = found.record
        if record is None:
            record = Faculty(user=user, title=data["title"], full_name=name, slug=_unique_slug(name), designation=data["designation"],
                             email=data["email"], is_public=False)
            record.save()
            run.created_count += 1
        else:
            record.user = user
            record.save(update_fields=["user", "updated_at"])
            run.updated_count += 1
        assign_role(user, role_key, by=by)
        audit.log("create" if found.action != "link" else "update", record, summary=f"{record} linked to the account {user.email}", actor=by,
                  changes=audit.diff({"account": ""}, {"account": user.email, "account_created": created, "listed_publicly": record.is_public}))
        users.append(user)
    run.save(update_fields=["created_count", "updated_count", "skipped_count", "updated_at"])
    run.users.add(*users)
    audit.log("create", run, summary=f"Imported faculty: {run.created_count} new, {run.updated_count} linked", actor=by,
              changes=audit.diff({}, {"new": run.created_count, "linked": run.updated_count, "skipped": run.skipped_count}))
    if send_invites:
        invite_run(run, by)
    return run


def invite_batch(batch, by):
    """Ask for a sign-in link for every student of a batch who has not set a password yet. Returns the counts of `queue_invitations`.

    Office staff only (PermissionDenied). The links are sent in the background. Students who have set a password, and accounts that are
    switched off, are left out and counted."""
    _require_office_staff(by)
    from core.invitations import queue_invitations

    return queue_invitations(User.objects.filter(student__batch=batch), by, source=f"Batch {batch}")


def not_yet_in():
    """How many students with an account have not set a password and never signed in (the people a round of invitations is for)."""
    return User.objects.filter(student__isnull=False, password__startswith="!", last_login__isnull=True, is_active=True).count()
