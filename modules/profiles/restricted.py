"""Restricted profile answers (category, disability, Aadhaar, bank): who may see them, and how every look is recorded.

The rules (docs/security/permission-matrix.md):
- Only office staff read them. Not the Dean, not the super admin, not teachers or coordinators.
- Every look needs a short written reason, typed into a small form, and writes an audit entry (`view_restricted`) with the reason and
  the names of the questions opened, never the answers.
- A change request for a restricted question keeps the old and the new answer encrypted. They appear only through the same
  reveal step (`reveal_change`), never on the changes page.
- An export with restricted columns is made by office staff, with a reason; the audit entry holds the number of students and their
  ids (never the values), and every current Dean is told.
- A form designer may mark a question restricted, but may not un-restrict one that already has answers.
- A question is restricted when ANY version of its form marks it (`restricted_keys`): an export or a change request never judges it by the
  one version that happens to be read last.

Errors: `PermissionDenied` for the wrong person, `RestrictedProblem` (a readable message) for a missing or too short reason.
"""
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core import audit, roles
from core.crypto import decrypt_json, encrypt_json
from core.notify import notify

from .models import FieldChangeRequest, FormField, FormResponse, FormResponseRevision

MIN_REASON = 10
MAX_REASON = 300


class RestrictedProblem(ValueError):
    """A readable reason a restricted-data action cannot go ahead."""


def can_open(user):
    """True for office staff only."""
    return bool(user and user.is_authenticated and user.has_role("office_staff"))


def require_reader(user):
    """Raise PermissionDenied unless the person is office staff."""
    if not can_open(user):
        raise PermissionDenied("Only office staff open restricted answers.")


def clean_reason(text):
    """The reason in plain text, or RestrictedProblem when it is missing or too short to mean anything."""
    reason = " ".join((text or "").split())
    if len(reason) < MIN_REASON:
        raise RestrictedProblem(f"Write a short reason (at least {MIN_REASON} letters) for opening restricted answers. It is recorded.")
    if len(reason) > MAX_REASON:
        raise RestrictedProblem(f"Keep the reason under {MAX_REASON} characters.")
    return reason


def restricted_fields(schema):
    """The restricted questions of a form version, in order."""
    return FormField.objects.filter(section__schema=schema, restricted=True, retired=False).order_by("section__order", "order")


def restricted_keys(lineage):
    """The keys of every question that any version of this form (its lineage) marks restricted, retired versions and retired questions too."""
    return set(FormField.objects.filter(section__schema__lineage=lineage, restricted=True).values_list("key", flat=True))


def reveal(response, user, reason):
    """Open one student's restricted answers. Returns (questions, answers) with the answers in clear.

    Writes `view_restricted` to the audit log with the reason and the question keys (not the answers).
    """
    require_reader(user)
    reason = clean_reason(reason)
    fields = list(restricted_fields(response.schema))
    audit.log("view_restricted", response, summary=f"Restricted answers of {response.student.full_name} opened. Reason: {reason}"[:255],
              actor=user, changes={"reason": reason, "student": str(response.student_id), "fields": [f.key for f in fields]})
    return fields, response.restricted_data


def reveal_change(change, user, reason):
    """Open the old and new answer of a change request for a restricted question. Returns (label, old, new) in clear.

    Writes `view_restricted` with the reason and the question key. For a change that is not restricted the values are plain
    and need no reason, but office staff still go through here so the page works the same way.
    """
    require_reader(user)
    reason = clean_reason(reason)
    old, new = change.values()
    label = FormField.objects.filter(section__schema=change.response.schema, key=change.field_key).values_list("label", flat=True).first() or change.field_key
    audit.log("view_restricted", change, summary=f"Restricted change request of {change.response.student.full_name} opened ({label}). Reason: {reason}"[:255],
              actor=user, changes={"reason": reason, "student": str(change.response.student_id), "fields": [change.field_key]})
    return label, old, new


def seal(value):
    """A value as encrypted text, to keep in a change request for a restricted question."""
    return encrypt_json({"value": value})


def export_with_restricted(user, schema, keys, responses, reason):
    """Rows for an export that includes restricted columns. Returns (header, rows).

    Office staff only, with a reason. The audit entry holds the number of students, their ids and the question keys, never the values.
    Every current Dean is told (in the portal and by email), because a person other than the Dean has just taken restricted data out.
    """
    from . import services

    require_reader(user)
    reason = clean_reason(reason)
    responses = list(responses)
    header, rows = services.export_rows(schema.lineage, keys, responses, include_restricted=True)
    ids = [str(r.student_id) for r in responses]
    restricted_keys = [f.key for f in FormField.objects.filter(section__schema__lineage=schema.lineage, key__in=keys, restricted=True).distinct()]
    audit.log("export", schema, summary=f"Exported restricted answers of {len(ids)} students ({', '.join(sorted(set(restricted_keys)))}). Reason: {reason}"[:255],
              actor=user, changes={"reason": reason, "count": len(ids), "students": ids, "fields": list(keys), "restricted_fields": sorted(set(restricted_keys))})
    notify(roles.holders("dean"), "Restricted student data was exported",
           f"{user.full_name} exported restricted answers ({', '.join(sorted(set(restricted_keys)))}) of {len(ids)} students. Reason given: {reason}",
           link=reverse("core:settings_audit"), kind="profile", email=True)
    return header, rows


def field_has_answers(field):
    """True if any student has already answered this restricted question (on any version of the form)."""
    lineage = field.section.schema.lineage
    blobs = FormResponse.objects.filter(schema__lineage=lineage).exclude(restricted_blob="").values_list("restricted_blob", flat=True)
    return any(decrypt_json(blob, strict=True).get(field.key) not in (None, "", [], {}) for blob in blobs)


def protect_existing_answers(schema, user=None):
    """When a form version goes live, move answers of its restricted questions out of the plain store into the encrypted one.

    Marking a question restricted after students answered it would otherwise leave their answers in clear in `data` (which letters
    and ID cards read). The clear copies that stay behind are sealed too: a change request for the question (any state) keeps its old and
    new answer encrypted from now on, and the revision history loses the answer it held in clear. Questions that any version of the form
    marks restricted are covered. Returns the number of answers moved. Safe to run twice. The audit entry names keys and counts, not values.
    """
    keys = sorted(restricted_keys(schema.lineage))
    if not keys:
        return 0
    moved = sealed = cleared = 0
    for response in FormResponse.objects.filter(schema__lineage=schema.lineage):
        hidden = {key: response.data[key] for key in keys if key in response.data}
        if not hidden:
            continue
        store = response.restricted_data
        store.update(hidden)
        response.set_restricted(store)
        for key in hidden:
            response.data.pop(key, None)
        response.save(update_fields=["data", "restricted_blob", "updated_at"])
        moved += len(hidden)
    for change in FieldChangeRequest.objects.filter(response__schema__lineage=schema.lineage, field_key__in=keys, restricted=False):
        change.old_value, change.new_value, change.restricted = seal(change.old_value), seal(change.new_value), True
        change.save(update_fields=["old_value", "new_value", "restricted", "updated_at"])
        sealed += 1
    for revision in FormResponseRevision.objects.filter(response__schema__lineage=schema.lineage).iterator(chunk_size=500):
        before = {k: v for k, v in (revision.data_before or {}).items() if k not in keys}
        after = {k: v for k, v in (revision.data_after or {}).items() if k not in keys}
        if before != revision.data_before or after != revision.data_after:
            revision.data_before, revision.data_after = before, after
            revision.save(update_fields=["data_before", "data_after", "updated_at"])
            cleared += 1
    if moved or sealed or cleared:
        audit.log("update", schema, summary=f"{moved} answers of newly restricted questions were encrypted ({', '.join(keys)})", actor=user,
                  changes={"after": {"encrypted_answers": moved, "sealed_change_requests": sealed, "cleared_revisions": cleared, "fields": keys}})
    return moved
