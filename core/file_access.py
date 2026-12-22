"""Who may open a private file, and the audit row that every open by someone else leaves behind.

Only the owner of a private file can open it, unless a module says who else may. There is no blanket rule: not the office, not the
Dean, not the platform admin. A module that shares files registers a rule, which gets the person and the file and answers "may they
open it?". A rule that knows what the file belongs to returns that object (a Grievance, a LeaveRequest) instead of True, and the
audit row then names it:

    from core import files

    @files.access_rule
    def supervisors_can_read_reports(user, stored_file):
        report = ProgressReport.objects.filter(file=stored_file, scholar__supervisions__faculty__user=user).first()
        return report or False

Use `user.has_role(...)` (it honours the role's dates) and `user.scope_ids(role, scope_type)` for scoped roles. A rule that raises
denies. `@files.access_rule(routine=True)` is for files that show up as thumbnails on a page (a roster of photos): the open is still
recorded, but once an hour per person and file, so a class list does not write sixty rows every time it loads.

Every open by someone who is not the owner writes an audit event (`record_open`): `view_restricted` for a restricted file,
`view_file` for the rest.
`core.files` re-exports everything here, so modules write `files.access_rule`.
"""
import datetime
from collections import namedtuple

_rules = []
Grant = namedtuple("Grant", "rule subject")  # which rule let the person in, and the object the rule says the file belongs to (or None)
OWNER = Grant(None, None)  # the owner needs no rule
ROUTINE_WINDOW = datetime.timedelta(hours=1)


def access_rule(fn=None, *, routine=False):
    """Register a rule: `fn(user, stored_file)` returns False, True, or the module's object the file belongs to. Use bare
    (`@files.access_rule`) or as `@files.access_rule(routine=True)` for thumbnails (see the module docstring)."""
    def register(rule):
        rule.routine = routine
        if rule not in _rules:
            _rules.append(rule)
        return rule

    return register(fn) if fn is not None else register


def grant(user, stored_file):
    """The first rule that lets `user` open the file, as Grant(rule, subject), or None. A rule that raises denies; it never crashes."""
    for rule in _rules:
        try:
            result = rule(user, stored_file)
        except Exception:  # noqa: BLE001 - a broken rule denies, never crashes
            continue
        if result:
            return Grant(rule, None if result is True else result)
    return None


def allowed_by_rules(user, stored_file):
    """True if any registered rule lets `user` open the file."""
    return grant(user, stored_file) is not None


def _subject_text(subject):
    """What to call the object a file belongs to in the audit summary: its kind and its reference number, never a name or a title."""
    ref = next((getattr(subject, name) for name in ("ref_no", "ticket_no", "serial_no") if getattr(subject, name, "")), "")
    return f"{subject._meta.verbose_name} {ref}".strip()


def record_open(user, stored_file, access):
    """Write the audit event for an open by someone who is not the owner (the owner's own opens are not recorded).

    `access` is what `StoredFile.access_for` returned. The event is `view_restricted` for a restricted file and `view_file` for the
    rest. It names the file by id (never by its name, which can identify a person) and, when the rule said so, the object it
    belongs to. A file shown through a routine rule is recorded at most once an hour per person. Returns the event, or None."""
    from . import audit

    if access is OWNER or stored_file.owner_id == user.id:
        return None
    action = "view_restricted" if stored_file.restricted else "view_file"
    if getattr(access.rule, "routine", False) and audit.seen_recently(user, action, stored_file, ROUTINE_WINDOW):
        return None
    subject = access.subject
    summary = "Opened a private file" + (f" of {_subject_text(subject)}" if subject is not None else "")
    changes = {"belongs_to": {"type": subject._meta.label, "id": str(subject.pk)}} if subject is not None else {}
    return audit.log(action, stored_file, summary=summary, changes=changes, actor=user)
