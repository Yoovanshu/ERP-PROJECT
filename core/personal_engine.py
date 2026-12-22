"""The generic export and anonymise code behind the module contract.

A module declares its personal data as `PersonalData` rows (core/modules.py). The defaults of `FCBModule.export_personal_data` and
`FCBModule.anonymise_personal_data` call the two functions here, so most modules write no code of their own:

    export_declared(declarations, user)      {"app.Model": [row, ...]}   the person's own rows, restricted fields included in clear
    anonymise_declared(declarations, user)   {"app.Model": rows changed}  every row kept, the declared fields replaced by their rules

The rules, per field: `blank` (empty text, empty list or object, no bytes), `null`, `hash` (a stable pseudonym that is never derived from
the old value), `placeholder:<text>`, `scrub` (free text, or every value of a JSON column, becomes the sentence "Text removed when personal
data was anonymised on <full date>"), `filename` ("file.<ext>"), `keep:<reason>`. A column that points at a private upload (`StoredFile`) or holds a file is also
SEALED: the file moves to the sealed folder and is never served (core/personal_files.py). Rows are updated in place with `update()`,
never deleted, so history and every link stay. Running twice changes nothing the second time. Values that are being removed are never
written to a log: the caller records which fields changed, not what they held.
"""
import datetime
import decimal
import hashlib
import uuid

from django.apps import apps
from django.db import models
from django.utils import timezone

from . import personal_files
from .templatetags.core_tags import fulldate

STORED_FILE = "core.StoredFile"
# Declared columns that hold a credential. They are declared so that anonymising empties them, but they are NEVER put in a person's download: a downloaded file
# can be saved, forwarded or read by whoever sits at the computer, and the two-step secret in it would let that person make valid codes.
SECRET_COLUMNS = frozenset({"core.User.password", "core.User.two_step_secret", "core.RecoveryCode.code_hash", "grievance.Grievance.access_code"})
SCRUBBED = "Text removed when personal data was anonymised on"


def scrub_text(on=None):
    """The sentence that takes the place of scrubbed free text: "Text removed when personal data was anonymised on Sunday, 18 October 2026"."""
    return f"{SCRUBBED} {fulldate(on or timezone.localdate())}"


def model_of(label):
    """The model class for "app_label.ModelName"."""
    return apps.get_model(label)


def person_rows(declaration, user):
    """The rows of the declared table that belong to this person (all of them, whatever the default manager hides)."""
    return narrow(model_of(declaration.model)._base_manager.filter(**{declaration.person: user.pk}), declaration)


def narrow(rows, declaration):
    """`rows` limited to the declaration's own `where` (a dict of filters or a Q object), when it has one: which linked rows are the person's own."""
    where = declaration.where
    if where is None or where == {}:
        return rows
    return rows.filter(where) if isinstance(where, models.Q) else rows.filter(**where)


def points_at_files(field):
    """True for a column that links to private uploads (a foreign key or many-to-many to `core.StoredFile`)."""
    return bool(field.is_relation and field.related_model is not None and field.related_model._meta.label == STORED_FILE)


def rule_parts(rule):
    """("keep", "the reason") for "keep:the reason"; ("blank", "") for "blank"."""
    kind, _, argument = str(rule).partition(":")
    return kind, argument


# --- the comments on a person's own requests -----------------------------------------------------------------------------------------

def approval_actions(declaration, user):
    """The decisions (with their comments) taken on the person's own requests, when the declared table is a kind of request that goes
    through an approval chain (leave, fee waiver, service request, hall booking, PhD award). Returns a queryset of `ApprovalAction`."""
    from .approvals import ApprovableMixin
    from .models import ApprovalAction

    model = model_of(declaration.model)
    if not issubclass(model, ApprovableMixin):
        return ApprovalAction.objects.none()
    ids = [str(pk) for pk in person_rows(declaration, user).values_list("pk", flat=True)]
    return ApprovalAction.objects.filter(object_type=model._meta.label, object_id__in=ids)


def scrub_approval_comments(declaration, user):
    """Scrub the comment of every decision on the person's own requests (approvers wrote them about the person). Returns the ids changed."""
    rows = approval_actions(declaration, user).exclude(comment="").exclude(comment__startswith=SCRUBBED)
    ids = list(rows.values_list("pk", flat=True))
    if ids:
        rows.model.objects.filter(pk__in=ids).update(comment=scrub_text())
    return ids


# --- export -------------------------------------------------------------------------------------------------------------------------

def _json(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, (decimal.Decimal, uuid.UUID)):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"stored": True, "bytes": len(bytes(value))}  # binary keys are not shown, only that they exist
    if isinstance(value, dict):
        return {str(key): _json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json(item) for item in value]
    return str(value)


def export_value(obj, field):
    """One column of one row as a JSON-safe value. Choices show their plain label; files show name, kind, date and link, never the bytes."""
    if field.many_to_many:
        items = list(getattr(obj, field.name).all())
        return [personal_files.file_entry(item) if points_at_files(field) else str(item) for item in items]
    value = getattr(obj, field.name)
    if isinstance(field, models.FileField):
        if obj._meta.label == STORED_FILE:  # a private upload: the link is the permission-checked page, never a path
            return personal_files.file_entry(obj)
        return personal_files.media_entry(value) if value else None
    if field.is_relation:
        if value is None:
            return None
        return personal_files.file_entry(value) if points_at_files(field) else str(value)
    if field.choices:
        return dict(field.flatchoices).get(value, value)
    return _json(value)


def export_declared(declarations, user):
    """The person's own rows for every declaration, merged per row (a table declared twice gives one row with all the declared columns).

    Returns {"app.Model": [{"id": ..., column: value, ...}, ...]}; a table with no row for this person is left out. The columns in `SECRET_COLUMNS` are never
    included (a declaration with nothing else to show is skipped)."""
    found = {}
    for declaration in declarations:
        model = model_of(declaration.model)
        shown = [name for name in declaration.fields if f"{declaration.model}.{name}" not in SECRET_COLUMNS]
        if not shown:
            continue
        rows = person_rows(declaration, user)
        if declaration.export_where:
            rows = rows.filter(**declaration.export_where)
        table = found.setdefault(declaration.model, {})
        for obj in rows.order_by("pk"):
            row = table.setdefault(obj.pk, {"id": str(obj.pk)})
            for name in shown:
                row[name] = export_value(obj, model._meta.get_field(name))
        for action in approval_actions(declaration, user).order_by("pk"):  # what approvers decided and wrote about the person's requests
            found.setdefault("core.ApprovalAction", {}).setdefault(action.pk, {"id": str(action.pk)}).update(
                {"request": action.object_type, "step": action.step_label, "decision": action.get_decision_display(),
                 "comment": action.comment, "at": action.at.isoformat()})
    return {label: [table[pk] for pk in sorted(table, key=str)] for label, table in found.items() if table}


# --- anonymise ----------------------------------------------------------------------------------------------------------------------

def pseudonym(obj, field):
    """A stable stand-in for a unique or identifying column. It is made from the row's id only, never from the old value, so it cannot
    be turned back into what was there. The same row always gets the same stand-in, so a second run changes nothing."""
    digest = hashlib.sha256(f"anonymised:{obj._meta.label}:{obj.pk}:{field.name}".encode()).hexdigest()[:12]
    if isinstance(field, models.EmailField):
        return f"anonymised-{digest}@anonymised.invalid"
    return f"anonymised-{digest}"[: field.max_length or 23]


def empty_value(field):
    """What "blank" means for this column: empty text, the column's own empty list or object, no bytes."""
    if isinstance(field, models.JSONField):
        return field.get_default()
    if isinstance(field, models.BinaryField):
        return b""
    if isinstance(field, (models.CharField, models.TextField)):
        return ""
    if field.null:
        return None
    raise ValueError(f"{field.model._meta.label}.{field.name} has no empty value: use the rule 'null'")


def replacement(obj, field, rule):
    """The value a rule puts in a column. Returns the value (the caller compares it with what is there)."""
    kind, argument = rule_parts(rule)
    if kind == "null":
        return None
    if kind == "blank":
        return empty_value(field)
    if kind == "placeholder":
        return (argument or "Removed")[: field.max_length or None]
    if kind == "hash":
        return pseudonym(obj, field)
    current = getattr(obj, field.attname)
    if kind == "scrub":
        return _scrub_json(current) if isinstance(field, models.JSONField) else _scrub_text(current)
    if kind == "filename":
        return personal_files.neutral_name(current)[: field.max_length or None] if current else current
    raise ValueError(f"Unknown anonymise rule {rule!r} for {field.model._meta.label}.{field.name}")


def _scrub_text(current):
    """The sentence, unless the text is empty (nothing to remove) or already scrubbed (on whatever day), so a second run changes nothing."""
    return current if not current or str(current).startswith(SCRUBBED) else scrub_text()


def _scrub_json(value):
    """The same structure with every value replaced by the sentence (keys, lists and empty values stay), so no answer is left behind."""
    if value is None or value == "" or value == {} or value == []:
        return value
    if isinstance(value, dict):
        return {key: _scrub_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_json(item) for item in value]
    return value if isinstance(value, str) and value.startswith(SCRUBBED) else scrub_text()


def _same(current, new):
    if isinstance(current, memoryview):
        current = bytes(current)
    return current == new


def _anonymise_row(obj, declaration):
    """Apply one declaration to one row. Returns True when anything about the row changed (a column, or a sealed file)."""
    model = obj.__class__
    changes, sealed = {}, False
    for name in declaration.fields:
        field = model._meta.get_field(name)
        rule = declaration.anonymise[name]
        kind, _ = rule_parts(rule)
        if field.many_to_many:  # the files linked to the row are sealed; the links stay, as history
            if points_at_files(field):
                sealed |= any([personal_files.seal_stored_file(stored) for stored in getattr(obj, name).all()])
            continue
        if isinstance(field, models.FileField):
            if obj._meta.label == STORED_FILE:  # a private upload: the row keeps its place and points at the sealed copy
                sealed |= personal_files.seal_stored_file(obj)
            elif getattr(obj, name):  # a public upload held in the row: out of the public folder, the column emptied
                sealed |= personal_files.seal_media_file(getattr(obj, name))
                changes[name] = ""
            continue
        if points_at_files(field):
            stored = getattr(obj, name)
            if stored is not None:
                sealed |= personal_files.seal_stored_file(stored)
                if kind in ("null", "blank"):
                    changes[field.attname] = None
            continue
        if kind == "keep":
            continue
        new = replacement(obj, field, rule)
        if not _same(getattr(obj, field.attname), new):
            changes[field.attname] = new
    if changes:
        if any(f.name == "updated_at" for f in model._meta.concrete_fields):
            changes["updated_at"] = timezone.now()
        model._base_manager.filter(pk=obj.pk).update(**changes)
    return bool(changes) or sealed


def anonymise_declared(declarations, user):
    """Apply every declaration to the person's rows. Returns {"app.Model": number of rows changed}; a table with nothing to change is left out.

    Every row stays. Safe to run twice: the second run finds nothing left to change and returns an empty dict."""
    changed = {}
    for declaration in declarations:
        for obj in list(person_rows(declaration, user)):
            if _anonymise_row(obj, declaration):
                changed.setdefault(declaration.model, set()).add(obj.pk)
        for pk in scrub_approval_comments(declaration, user):
            changed.setdefault("core.ApprovalAction", set()).add(pk)
    return {label: len(pks) for label, pks in changed.items()}
