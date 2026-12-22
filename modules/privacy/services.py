"""Privacy rules: the notice (versions), acknowledging it, and consent (given and withdrawn). Views and the middleware call these functions.

The notice
    current_notice()                  the version people are shown now, or None
    publish_notice(by, ...)           the data protection officer adds a NEW version and makes it current; an old version is never edited
    has_acknowledged(user)            has this person pressed "I have read this" for the current version?
    acknowledge(user)                 record it (this is an acknowledgement, not a consent for the use of core data)

Consent
    consent_rows(user)                the purposes offered to this person and where each stands
    give_consent(user, key)           an unticked box ticked by the person; refused for a person under 18 (a guardian's consent is needed)
    withdraw_consent(user, key, by)   one step, no reason asked; sets `withdrawn_at`, never deletes
    record_guardian_consent(...)      office staff record a parent's or guardian's consent for a student under 18

Events: "privacy.notice_published" (version), "privacy.consent_given" and "privacy.consent_withdrawn" (user_id, purpose).
"""
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from core import audit, events
from core.notify import notify

from . import minors, purposes
from .models import ACKNOWLEDGED, ConsentRecord, PrivacyNotice

OFFICER_ROLE = "data_protection_officer"
MAX_BODY = 60_000


class PrivacyProblem(Exception):
    """A readable reason a privacy action cannot go ahead. The message is shown to the person."""


def require_officer(user):
    """Raise PermissionDenied unless `user` is an active data protection officer today."""
    if user is None or not user.is_authenticated or not user.is_active or not user.has_role(OFFICER_ROLE):
        raise PermissionDenied("Only the data protection officer does this.")


# --- the notice ----------------------------------------------------------------------------------------------------------------------

def current_notice():
    """The version of the privacy notice people are shown now, or None when none has been published."""
    return PrivacyNotice.objects.filter(is_current=True).first()


@transaction.atomic
def publish_notice(by, version, title, body, is_draft=False):
    """Add a NEW version of the privacy notice and make it the current one. Returns the new `PrivacyNotice`.

    Inputs: the data protection officer (`by`), a version name never used before (for example "1.0"), a title, the text (see markup.py for the few marks it
    understands) and whether the university has not approved it yet. An old version is never edited: its row stays as it was and only stops being current.
    Raises PermissionDenied (not the officer) or PrivacyProblem (a missing or repeated version, an empty or very long text). Writes one audit entry
    ("Published") and publishes "privacy.notice_published". Everyone must acknowledge the new version once, the next time they use the portal.
    """
    require_officer(by)
    version, title, body = (version or "").strip(), (title or "").strip(), (body or "").strip()
    if not version or len(version) > 40:
        raise PrivacyProblem("Give the version a short name, for example 1.0.")
    if PrivacyNotice.objects.filter(version__iexact=version).exists():
        raise PrivacyProblem(f"There is already a version called {version}. Choose a new name; a published version is never changed.")
    if not title or len(title) > 160:
        raise PrivacyProblem("Give the notice a title of up to 160 characters.")
    if len(body) < 50 or len(body) > MAX_BODY:
        raise PrivacyProblem("The notice text is empty or far too long. Paste the whole text of the notice.")
    previous = current_notice()
    PrivacyNotice.objects.filter(is_current=True).update(is_current=False)
    notice = PrivacyNotice.objects.create(version=version, title=title, body=body, is_draft=is_draft, is_current=True, published_by=by)
    audit.log("publish", notice, summary=f"Privacy notice version {version} published" + (" (draft)" if is_draft else ""), actor=by,
              changes=audit.diff({"current_version": previous.version if previous else ""}, {"current_version": version, "draft": is_draft}))
    events.publish("privacy.notice_published", version=version)
    return notice


def has_acknowledged(user, notice=None):
    """True when `user` has acknowledged the current notice (or the given one). True when there is no notice to acknowledge."""
    notice = notice or current_notice()
    if notice is None:
        return True
    return ConsentRecord.objects.filter(user=user, purpose=ACKNOWLEDGED, notice_version=notice.version, withdrawn_at__isnull=True).exists()


def acknowledge(user, how="page"):
    """Record that `user` has read the current notice. Safe to repeat: a second press adds nothing. Returns the `ConsentRecord`, or None when no notice exists.

    This is an acknowledgement, not consent for the core processing. Writes one audit entry.
    """
    notice = current_notice()
    if notice is None:
        return None
    found = ConsentRecord.objects.filter(user=user, purpose=ACKNOWLEDGED, notice_version=notice.version, withdrawn_at__isnull=True).first()
    if found:
        return found
    record = ConsentRecord.objects.create(user=user, purpose=ACKNOWLEDGED, notice_version=notice.version, how=how)
    audit.log("create", record, summary=f"Privacy notice {notice.version} acknowledged", actor=user)
    return record


# --- consent -------------------------------------------------------------------------------------------------------------------------

def active_consent(user, key):
    """The consent in force for this purpose (a `ConsentRecord` with no `withdrawn_at`), or None."""
    return ConsentRecord.objects.filter(user=user, purpose=key, withdrawn_at__isnull=True).first()


def consent_rows(user):
    """The optional purposes offered to `user`, in order: [{"purpose", "record" (the consent in force or None), "needs_guardian"}].

    `needs_guardian` is True for a person under 18 whose purpose has no consent in force: only a parent's or guardian's consent, recorded by the
    office, can switch it on."""
    young = minors.is_minor(user)
    found = {record.purpose: record for record in ConsentRecord.objects.filter(user=user, withdrawn_at__isnull=True).exclude(purpose=ACKNOWLEDGED)}
    return [{"purpose": p, "record": found.get(p.key), "needs_guardian": young and p.key not in found} for p in purposes.for_user(user)]


def _purpose_for(user, key):
    purpose = purposes.get(key)
    if purpose is None or purpose not in purposes.for_user(user):
        raise PrivacyProblem("That choice is not offered to you.")
    return purpose


@transaction.atomic
def give_consent(user, key, how="page"):
    """Record that `user` ticked the box for one optional purpose. Returns the `ConsentRecord` (the one already in force if there is one).

    Raises PrivacyProblem for a purpose not offered to this person, when no privacy notice exists (the record must name its version), and for a
    person under 18 (their parent's or guardian's consent is recorded by the office, `record_guardian_consent`). Writes one audit entry and publishes
    "privacy.consent_given"."""
    purpose = _purpose_for(user, key)
    notice = current_notice()
    if notice is None:
        raise PrivacyProblem("There is no privacy notice yet, so a choice cannot be recorded.")
    if minors.is_minor(user):
        raise PrivacyProblem("You are under 18, so your parent or guardian has to agree first. The department office records it for you.")
    found = active_consent(user, key)
    if found:
        return found
    try:
        with transaction.atomic():
            record = ConsentRecord.objects.create(user=user, purpose=key, notice_version=notice.version, how=how)
    except IntegrityError:  # the same box was ticked twice at once: the first one stands
        return active_consent(user, key)
    audit.log("create", record, summary=f"Consent given: {purpose.key} (notice {notice.version})", actor=user)
    events.publish("privacy.consent_given", user_id=user.pk, purpose=key)
    return record


@transaction.atomic
def withdraw_consent(user, key, by=None):
    """Withdraw the consent in force for one purpose: sets `withdrawn_at` (the row stays). Returns the record, or None when nothing was in force.

    The person withdraws their own consent in one step, with no reason asked, whoever gave it. Office staff may also withdraw a guardian's consent
    for a student (`by`). Raises PermissionDenied for anyone else. Writes one audit entry and publishes "privacy.consent_withdrawn"."""
    by = by or user
    record = active_consent(user, key)
    if record is None:
        return None
    if by.pk != user.pk and not (record.how == "guardian" and by.has_role("office_staff")):
        raise PermissionDenied("Only the person, or the office for a guardian's consent, can withdraw a consent.")
    record.withdrawn_at = timezone.now()
    record.save(update_fields=["withdrawn_at", "updated_at"])
    audit.log("update", record, summary=f"Consent withdrawn: {key}", actor=by, changes=audit.diff({"withdrawn": False}, {"withdrawn": True}))
    events.publish("privacy.consent_withdrawn", user_id=user.pk, purpose=key)
    return record


@transaction.atomic
def record_guardian_consent(student, keys, guardian_name, by):
    """Office staff record that a parent or guardian agreed to optional purposes for a student under 18. Returns the new records.

    Inputs: the student, the purpose keys, the guardian's name (as seen on the signed form) and `by` (office staff only). The guardian's documents
    are looked at, never copied. Raises PermissionDenied (not office staff) or PrivacyProblem (the student is 18 or over, has no account, no name or
    purpose was given, or there is no notice). Purposes already in force are skipped. The student is told. Writes one audit entry per consent."""
    if by is None or not by.is_authenticated or not by.has_role("office_staff"):
        raise PermissionDenied("Only office staff record a guardian's consent.")
    if not student.is_minor:
        raise PrivacyProblem("This student is 18 or over. They give or withdraw consent themselves.")
    user = student.user
    if user is None:
        raise PrivacyProblem("This student has no account yet, so there is nothing to switch on.")
    name = " ".join((guardian_name or "").split())
    if not name or len(name) > 120:
        raise PrivacyProblem("Write the parent's or guardian's name as it appears on the signed form.")
    chosen = [_purpose_for(user, key).key for key in dict.fromkeys(keys or [])]
    if not chosen:
        raise PrivacyProblem("Choose at least one purpose the guardian agreed to.")
    notice = current_notice()
    if notice is None:
        raise PrivacyProblem("There is no privacy notice yet, so a consent cannot be recorded.")
    made = []
    for key in chosen:
        if active_consent(user, key):
            continue
        record = ConsentRecord.objects.create(user=user, purpose=key, notice_version=notice.version, how="guardian", guardian_name=name, recorded_by=by)
        audit.log("create", record, summary=f"Guardian consent recorded: {key} (notice {notice.version})", actor=by)
        events.publish("privacy.consent_given", user_id=user.pk, purpose=key)
        made.append(record)
    if made:
        notify([user], "Your guardian's consent was recorded", "The office recorded that your parent or guardian agreed to the choices you can see in My data. "
               "You can withdraw any of them there at any time.", link=reverse("privacy:my_data"), kind="privacy")
    return made


def consent_history(user):
    """Every consent record of a person, newest first (the rows are never deleted), for My data."""
    return ConsentRecord.objects.filter(Q(user=user) & ~Q(purpose=ACKNOWLEDGED)).order_by("-given_at")
