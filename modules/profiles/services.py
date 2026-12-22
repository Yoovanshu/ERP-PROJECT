"""Profile Builder rules: which form a student fills, validating and saving answers,
submitting, verifying, change requests, versions and exports.

Events: "profile.submitted", "profile.verified", "profile.returned" (student_id).
"""
import datetime
import re

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import audit, events, roles
from core.notify import notify
from modules.people.rules import plausible_birth_date

from . import patterns, restricted
from .models import FieldChangeRequest, FormField, FormResponse, FormResponseRevision, FormSchema, FormSection

FILE_TYPES = {"file", "photo", "signature"}
DOB_KEY = "date_of_birth"  # the one source of a date of birth is Student.date_of_birth; this answer is a display of it (see answers_of)
ADDRESS_PARTS = [("line1", "House and street"), ("line2", "Area or locality"), ("city", "City"), ("state", "State"), ("pin", "PIN code")]


def require_office_staff(user):
    """Verifying, sending back and deciding changes are office staff's work. The Dean reads; nobody else does either."""
    if not (user and user.is_authenticated and user.has_role("office_staff")):
        raise PermissionDenied("Only office staff verify profiles and decide changes.")


# --- which form ----------------------------------------------------------------

def schema_for(student):
    """The newest published form for this student's type (and programme, if the form is limited)."""
    rows = FormSchema.objects.filter(status="published", audience_types=student.student_type_id).order_by("-published_at")
    for schema in rows:
        programmes = list(schema.audience_programmes.values_list("id", flat=True))
        if not programmes or student.programme_id in programmes:
            return schema
    return None


def response_for(student, create=True):
    """The student's response for the current form. Moves an answer set from an older version forward."""
    schema = schema_for(student)
    if schema is None:
        return None
    response = FormResponse.objects.filter(student=student, schema=schema).first()
    if response:
        return response
    older = FormResponse.objects.filter(student=student, schema__lineage=schema.lineage).order_by("-schema__version").first()
    if older:
        older.schema = schema
        if older.status == "verified" and missing_required(older):
            older.status = "draft"
        older.progress = progress(older)
        older.save()
        return older
    if not create:
        return None
    return FormResponse.objects.create(student=student, schema=schema)


# --- visibility and progress ------------------------------------------------------------

def applies(field, student_type):
    return not field.applies_to_types or student_type in field.applies_to_types


def is_visible(field, answers):
    rule = field.visible_if or {}
    if not rule.get("field"):
        return True
    value = answers.get(rule["field"])
    wanted = rule.get("equals")
    if isinstance(value, list):
        return wanted in value
    return str(value or "") == str(wanted or "")


def answers_of(response):
    """All the answers by key (restricted ones included). The date of birth is always the one on the student record, when the record has one."""
    data = dict(response.data)
    data.update(response.restricted_data)
    born = response.student.date_of_birth
    if born:
        data[DOB_KEY] = born.isoformat()
    return data


def visible_fields(response, include_restricted=True):
    answers = answers_of(response)
    student_type = response.student.student_type_id
    rows = []
    for field in response.schema.fields():
        if not applies(field, student_type) or not is_visible(field, answers):
            continue
        if field.restricted and not include_restricted:
            continue
        rows.append(field)
    return rows


def _filled(value):
    if value in (None, "", [], {}):
        return False
    if isinstance(value, dict):
        return any(str(v).strip() for v in value.values())
    if isinstance(value, list):
        return any(r for r in value)
    return True


def missing_required(response):
    answers = answers_of(response)
    return [f for f in visible_fields(response) if f.required and not _filled(answers.get(f.key))]


def progress(response):
    required = [f for f in visible_fields(response) if f.required]
    if not required:
        return 100
    answers = answers_of(response)
    done = sum(1 for f in required if _filled(answers.get(f.key)))
    return round(done * 100 / len(required))


# --- validating values ---------------------------------------------------------------

def clean_value(field, raw):
    """Turn posted data into the stored value. Returns (value, error). `raw` is a dict of posted strings."""
    rules = field.validation or {}
    kind = field.field_type
    value = (raw.get("value") or "").strip() if isinstance(raw.get("value"), str) else raw.get("value")
    if kind == "address":
        value = {key: (raw.get(key) or "").strip() for key, _ in ADDRESS_PARTS}
        if value["pin"] and not re.fullmatch(r"[1-9][0-9]{5}", value["pin"]):
            return None, "Enter a six-digit PIN code."
        return value, None
    if kind == "table":
        columns = field.options or ["Item"]
        rows, index = [], 0
        while f"r{index}_c0" in raw:
            row = {col: (raw.get(f"r{index}_c{c}") or "").strip() for c, col in enumerate(columns)}
            if any(row.values()):
                rows.append(row)
            index += 1
        return rows, None
    if kind == "multichoice":
        chosen = raw.getlist("value") if hasattr(raw, "getlist") else raw.get("value") or []
        if any(c not in field.options for c in chosen):
            return None, "Choose from the options given."
        return chosen, None
    if kind == "boolean":
        return (value if value in ("Yes", "No") else ""), None
    if value in (None, ""):
        return "", None
    if kind in ("text", "textarea"):
        if not isinstance(value, str):
            value = str(value)
        limit = int(rules.get("max_length") or patterns.TEXT_LIMITS[kind])  # always a limit: it comes before any pattern is tried
        if len(value) > limit:
            return None, f"Use at most {limit} characters."
        if rules.get("min_length") and len(value) < int(rules["min_length"]):
            return None, f"Use at least {rules['min_length']} characters."
        if rules.get("pattern") and not patterns.matches(rules["pattern"], value):
            return None, rules.get("pattern_message") or "This does not look right. Check the format."
    elif kind == "number":
        try:
            number = float(value)
        except ValueError:
            return None, "Enter a number."
        if rules.get("min") not in (None, "") and number < float(rules["min"]):
            return None, f"The smallest allowed is {rules['min']}."
        if rules.get("max") not in (None, "") and number > float(rules["max"]):
            return None, f"The largest allowed is {rules['max']}."
        value = int(number) if number.is_integer() else number
    elif kind == "date":
        try:
            day = datetime.date.fromisoformat(value)
        except ValueError:
            return None, "Enter a date."
        if field.key == DOB_KEY and not plausible_birth_date(day):
            return None, "Enter your real date of birth."
    elif kind == "email":
        if len(value) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            return None, "Enter an email address like name@example.com."
    elif kind == "phone":
        digits = re.sub(r"[^0-9+]", "", value)
        if not re.fullmatch(r"\+?[0-9]{10,13}", digits):
            return None, "Enter a mobile number with 10 digits."
        value = digits
    elif kind == "choice":
        if value not in field.options:
            return None, "Choose one of the options."
    return value, None


# --- saving answers --------------------------------------------------------------------

def _record(response, before, user, note=""):
    FormResponseRevision.objects.create(response=response, data_before=before, data_after=response.data, changed_by=user, note=note)


@transaction.atomic
def save_answer(response, field, value, user):
    """Store one answer (already cleaned). Restricted answers go to the encrypted store. Returns the response."""
    if response.status in ("submitted", "verified") and user == response.student.user:
        if response.status == "verified" and field.lock_after_verify:
            raise PermissionError("This answer is verified. Ask for a change instead.")
    if field.key == DOB_KEY and response.student.date_of_birth is not None:
        if str(value) != response.student.date_of_birth.isoformat():
            raise PermissionError("Your date of birth comes from your student record. If it is wrong, ask for a correction in My data, or tell the office.")
        return response  # nothing to store: the student record already holds it
    before = dict(response.data)
    if field.restricted:
        store = response.restricted_data
        store[field.key] = value
        response.set_restricted(store)
        response.data.pop(field.key, None)
    else:
        response.data[field.key] = value
    response.progress = progress(response)
    response.save()
    if response.status != "draft":
        _record(response, before, user, f"Changed {field.label}")
    return response


def submit(response, user):
    """Send to the office. Returns a list of fields still missing (nothing is sent if the list is not empty)."""
    missing = missing_required(response)
    if missing:
        return missing
    response.status = "submitted"
    response.submitted_at = timezone.now()
    response.progress = 100
    response.save(update_fields=["status", "submitted_at", "progress", "updated_at"])
    notify(roles.holders("office_staff"), f"Profile submitted: {response.student}", f"{response.student.class_label}", link=reverse("profiles:review", args=[response.pk]), kind="profile")
    audit.log("update", response, summary=f"Profile submitted by {response.student}", actor=user)
    events.publish("profile.submitted", student_id=str(response.student_id))
    return []


def _fill_date_of_birth(response, user):
    """When the student record has no date of birth, the one the student gave becomes the record's, at verification. The record is the one source
    from then on; a profile answer is only a display of it. Audited without the date."""
    student = response.student
    if student.date_of_birth is not None or not response.data.get(DOB_KEY):
        return
    try:
        day = datetime.date.fromisoformat(str(response.data[DOB_KEY]))
    except ValueError:
        return
    if plausible_birth_date(day):
        student.date_of_birth = day
        student.save(update_fields=["date_of_birth", "updated_at"])
        audit.log("update", student, summary="Date of birth set from the verified profile", actor=user,
                  changes={"field": "date_of_birth", "source": "verified profile"})


def verify(response, user):
    """Mark a submitted profile verified. Office staff only. Publishes "profile.verified".
    If the student record has no date of birth yet, the verified answer is copied onto it (the record is the single source)."""
    require_office_staff(user)
    _fill_date_of_birth(response, user)
    response.status = "verified"
    response.verified_by = user
    response.verified_at = timezone.now()
    response.office_comment = ""
    response.save(update_fields=["status", "verified_by", "verified_at", "office_comment", "updated_at"])
    if response.student.user_id:
        notify([response.student.user], "Your profile is verified", "You can now request certificates and your ID card.",
               link=reverse("profiles:mine"), kind="profile")
    audit.log("approve", response, summary=f"Profile verified: {response.student}", actor=user)
    events.publish("profile.verified", student_id=str(response.student_id))
    return response


def send_back(response, user, comment):
    """Return a profile to the student with a note. Office staff only. Publishes "profile.returned"."""
    require_office_staff(user)
    if not comment.strip():
        raise ValueError("Tell the student what to fix.")
    response.status = "needs_correction"
    response.office_comment = comment.strip()
    response.save(update_fields=["status", "office_comment", "updated_at"])
    if response.student.user_id:
        notify([response.student.user], "Your profile needs a correction", comment, link=reverse("profiles:mine"), kind="profile")
    audit.log("reject", response, summary=f"Profile sent back: {response.student}", actor=user)
    events.publish("profile.returned", student_id=str(response.student_id))
    return response


STRUCTURED_TYPES = {"address", "table", "multichoice"}  # answers with several parts; a change request holds them as one typed line, as it always did


def clean_change_value(field, new_value):
    """The value a change request may carry for this question, checked the way an answer typed in the form is (the same `clean_value`).
    Returns the cleaned value. Raises ValueError with a plain sentence when the question cannot be changed by a request (a photo, signature or file,
    whose answer is the id of a stored file and must never be typed) or the value is not valid. An answer with several parts (address, table, multiple
    choice) is kept as the one line the student typed, up to the longest text answer."""
    if field.field_type in FILE_TYPES:
        raise ValueError("A photo or file cannot be changed with a request. Ask the office to send your profile back, then upload the new one.")
    if field.field_type in STRUCTURED_TYPES and isinstance(new_value, (dict, list)):
        return new_value  # already in the form's own shape (only code can send one)
    text = "" if new_value is None else (new_value if isinstance(new_value, str) else str(new_value)).strip()
    if field.field_type in STRUCTURED_TYPES:
        if len(text) > patterns.TEXT_LIMITS["textarea"]:
            raise ValueError(f"Use at most {patterns.TEXT_LIMITS['textarea']} characters.")
        return text
    value, error = clean_value(field, {"value": text})
    if error:
        raise ValueError(error)
    return value


def request_change(response, field, new_value, reason, user, evidence=None):
    """The student asks to correct a verified answer. The office decides in `decide_change`. Raises ValueError (a plain sentence) for a photo or
    file question and for a value that does not pass the question's own rules.

    For a restricted question the old and the new answer are stored encrypted (core.crypto) and the request is marked `restricted`:
    the changes page never shows them, and the office opens them only through the audited reveal step (restricted.reveal_change).
    """
    if field.key == DOB_KEY:
        try:
            day = datetime.date.fromisoformat(str(new_value))
        except ValueError:
            day = None
        if day is None or not plausible_birth_date(day):
            raise ValueError("Enter your real date of birth, for example 2001-05-14.")
    new_value = clean_change_value(field, new_value)
    old = answers_of(response).get(field.key)
    if field.restricted:
        return FieldChangeRequest.objects.create(response=response, field_key=field.key, old_value=restricted.seal(old),
                                                 new_value=restricted.seal(new_value), restricted=True, reason=reason, evidence=evidence)
    return FieldChangeRequest.objects.create(response=response, field_key=field.key, old_value=old, new_value=new_value,
                                             reason=reason, evidence=evidence)


@transaction.atomic
def decide_change(change, approve, user):
    """Approve or reject a change request. Office staff only. Approving writes the new answer into the profile (the encrypted store
    for a restricted question) and keeps a revision. The audit entry names the question and says whether it is restricted; it never
    holds an answer, old or new, restricted or plain. A question that any version of the form marks restricted is treated as restricted
    even when the request was made before that: its answers go to the encrypted store and the request is sealed.
    Raises ValueError when approving a value the question's own rules refuse (see `clean_change_value`); nothing is changed then, and the request can still be rejected."""
    require_office_staff(user)
    locked = change.restricted or change.field_key in restricted.restricted_keys(change.response.schema.lineage)
    old, new = change.values()
    field = FormField.objects.filter(section__schema=change.response.schema, key=change.field_key).first()
    if approve and field:
        new = clean_change_value(field, new)  # a request saved before this check existed may carry a value the question does not allow: refuse it here (ValueError), reject it instead
    if locked and not change.restricted:  # made while the question was still plain: seal the clear copies now
        change.old_value, change.new_value, change.restricted = restricted.seal(old), restricted.seal(new), True
    change.decide(user, approve)
    change.save()
    if approve and field:
        before = dict(change.response.data)
        if locked:
            store = change.response.restricted_data
            store[field.key] = new
            change.response.set_restricted(store)
            change.response.data.pop(field.key, None)
            before.pop(field.key, None)  # the revision keeps no clear copy of a restricted answer
        elif field.key == DOB_KEY:  # the student record holds the date of birth; the profile only shows it
            student = change.response.student
            try:
                day = datetime.date.fromisoformat(str(new))
            except ValueError:
                day = None
            if day is not None and plausible_birth_date(day):
                student.date_of_birth = day
                student.save(update_fields=["date_of_birth", "updated_at"])
        else:
            change.response.data[field.key] = new
        change.response.save()
        _record(change.response, before, user, f"Approved change to {field.label}")
    shown = {"field": change.field_key, "restricted": True} if locked else {"field": change.field_key, "value": audit.HIDDEN}  # an answer is never written to the log
    audit.log("approve" if approve else "reject", change, summary=f"Change to {change.field_key} for {change.response.student}", actor=user,
              changes={"before": shown, "after": shown})
    if change.response.student.user_id:
        notify([change.response.student.user], f"Your change request was {'approved' if approve else 'not approved'}", "",
               link=reverse("profiles:mine"), kind="profile")
    return change


# --- versions ---------------------------------------------------------------------------

@transaction.atomic
def publish(schema, user):
    """Make a draft live. Older published versions of the same form are retired."""
    FormSchema.objects.filter(lineage=schema.lineage, status="published").exclude(pk=schema.pk).update(status="retired")
    schema.status = "published"
    schema.published_at = timezone.now()
    schema.published_by = user
    schema.save(update_fields=["status", "published_at", "published_by", "updated_at"])
    audit.log("publish", schema, summary=f"Form published: {schema}", actor=user)
    restricted.protect_existing_answers(schema, user)  # answers of questions newly marked restricted move into the encrypted store
    return schema


@transaction.atomic
def new_draft(schema, user=None):
    """Copy a form (sections and fields, keys unchanged) into a new draft version."""
    existing = FormSchema.objects.filter(lineage=schema.lineage, status="draft").first()
    if existing:
        return existing
    version = (FormSchema.objects.filter(lineage=schema.lineage).order_by("-version").first().version or 0) + 1
    draft = FormSchema.objects.create(name=schema.name, lineage=schema.lineage, version=version, status="draft",
                                      description=schema.description, consent_text=schema.consent_text)
    draft.audience_types.set(schema.audience_types.all())
    draft.audience_programmes.set(schema.audience_programmes.all())
    for section in schema.sections.all():
        fields = list(section.fields.all())
        copy = FormSection.objects.create(schema=draft, title=section.title, description=section.description, order=section.order)
        for field in fields:
            field.pk = None
            field.id = None
            field.section = copy
            field.save()
    audit.log("create", draft, summary=f"New draft of {schema.name}", actor=user)
    return draft


def export_rows(schema_lineage, keys, responses, include_restricted=False):
    """Header and rows for Excel. Keys are field keys; restricted keys only when asked for."""
    fields = {f.key: f for f in FormField.objects.filter(section__schema__lineage=schema_lineage)}
    hidden_keys = restricted.restricted_keys(schema_lineage)  # restricted in ANY version of the form, not only the one read last
    header = ["Name", "Programme", "Batch", "Section", "Status"] + [fields[k].label for k in keys if k in fields]
    rows = []
    for response in responses:
        answers = answers_of(response)  # restricted keys are never read below unless include_restricted
        row = [response.student.full_name, response.student.programme.short_name, response.student.batch.label,
               response.student.section.label if response.student.section else "", response.get_status_display()]
        for key in keys:
            if key not in fields:
                continue
            if key in hidden_keys and not include_restricted:
                row.append("(restricted)")
                continue
            value = answers.get(key, "")
            if isinstance(value, dict):
                value = ", ".join(v for v in value.values() if v)
            elif isinstance(value, list):
                value = "; ".join(" / ".join(str(x) for x in (v.values() if isinstance(v, dict) else [v])) for v in value)
            row.append(value)
        rows.append(row)
    return header, rows
