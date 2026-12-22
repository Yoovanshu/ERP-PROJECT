"""Personal data across the whole site (DPDP Act 2023): what is held, a person's download, and anonymising a person.

Every module declares its personal data in `personal_data()` (core/modules.py). This file reads those declarations for ALL modules,
switched on or off, because data protection does not stop when a feature is switched off.

    declarations()                    [(module, PersonalData), ...] in dependency order
    exemptions()                      {"app.Model" or "app.Model.field": (module key, reason)} for links to a person that are not declared
    export_person(user)               everything held about one person, in one dict with a header
    anonymise_person(user, reason, by)  replace the person's personal fields in every module; every row and all history stay
    is_anonymised(user)               True once the account carries the stand-in address

Erasure here means anonymising, never deleting: rows, links and history stay, personal fields are replaced.
The audit log is the one thing left alone: it is append only and kept to meet legal duties.

Every anonymising also writes one line (account number, date, reason code, nothing else) to the erasure ledger, a file outside the database and
outside the backups (core/erasure_ledger.py). A restore brings an anonymised person back as they were on the day of the backup, and
`manage.py reapply_erasures` reads the ledger and anonymises them again.
"""
import logging

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from . import accounts, audit, erasure_ledger, events
from .modules import registry
from .personal_engine import rule_parts, scrub_text

logger = logging.getLogger("fcb.personal_data")
OFFICER_ROLE = "data_protection_officer"
STAND_IN_DOMAIN = "anonymised.invalid"  # a reserved name: no mail can ever be sent to it
MAX_REASON = 200


def declarations():
    """Every declaration of every module as (module, PersonalData), in dependency order. Modules that are switched off are included."""
    return [(module, item) for module in registry.in_dependency_order() for item in module.personal_data()]


def exemptions():
    """Links to a person that are deliberately not declared: {"app.Model" or "app.Model.field": (module key, reason)}."""
    found = {}
    for module in registry.in_dependency_order():
        for key, reason in module.personal_data_exempt().items():
            found[key] = (module.key, reason)
    return found


def is_anonymised(user):
    """True when the account's address is the stand-in written by `anonymise_person`."""
    return str(user.email).endswith("@" + STAND_IN_DOMAIN)


def touched_fields(summary):
    """{"app.Model": [field, ...]} for the tables a summary says changed: the fields a rule other than "keep" can change. Names only, no values."""
    touched = {}
    for _, item in declarations():
        if item.model in summary:
            names = [name for name in item.fields if rule_parts(item.anonymise.get(name, "keep"))[0] != "keep"]
            touched.setdefault(item.model, set()).update(names)
    return {label: sorted(names) for label, names in sorted(touched.items()) if names}


# --- the person's download -----------------------------------------------------------------------------------------------------------

def export_person(user, by=None):
    """Everything the site holds about one person, merged from every module, as a JSON-safe dict:
    {"header": {"generated_at", "site", "person", "categories", "modules"}, "modules": {module key: {"app.Model": [row, ...]}}}.

    Inputs: the person, and `by` (who asked; the person themselves unless stated). Only the person's own records are included.
    Restricted answers (category, disability, Aadhaar, bank) are included in clear, because they are the person's own data. Files are
    listed by name, kind, date and the link the person opens them by; the bytes are not included. Writes one audit entry (an export)
    that names the tables, never the values. Raises nothing for a person with no data: the dict is simply empty.
    """
    data, categories = {}, set()
    for module in registry.in_dependency_order():
        held = module.export_personal_data(user)
        if held:
            data[module.key] = held
            categories.update(item.category for item in module.personal_data() if item.model in held)
    header = {
        "generated_at": timezone.now().isoformat(),
        "site": f"{settings.WAGTAIL_SITE_NAME}, {settings.FCB.get('DEPARTMENT', '')}".strip(", "),
        "person": {"id": user.pk},
        "categories": sorted(categories),
        "modules": sorted(data),
    }
    audit.log("export", user, summary=f"Personal data downloaded for user #{user.pk}", actor=by,
              changes={"models": {key: sorted(held) for key, held in data.items()}, "categories": header["categories"]})
    return {"header": header, "modules": data}


# --- anonymising ---------------------------------------------------------------------------------------------------------------------

def _clean_reason(reason):
    reason = " ".join((reason or "").split())
    if not reason:
        raise ValueError("Write a reason. It is kept in the audit log, so do not write the person's details in it.")
    if len(reason) > MAX_REASON:
        raise ValueError(f"Keep the reason under {MAX_REASON} characters.")
    return reason


def _check_allowed(user, by, system=False):
    """Raise PermissionDenied or ValueError, with a plain reason, when `by` may not anonymise `user`. Writes nothing.

    `system` is the re-application of a decision the officer already made (core/erasure_ledger.py): there is no officer to check then, but the
    last active super admin is still protected."""
    if not system:
        if by is None or not by.is_authenticated or not by.is_active or not by.has_role(OFFICER_ROLE):
            raise PermissionDenied("Only the data protection officer may anonymise a person's data.")
        if by.pk == user.pk:
            raise PermissionDenied("The data protection officer cannot anonymise their own account. Another officer does that.")
    if user.is_active:
        problem = accounts.last_admin_problem(user)
        if problem:
            raise ValueError(problem)


def _switch_off(user, by):
    """Switch the account off the usual way (roles ended, signed out everywhere, links called off) unless it is off already."""
    if not user.is_active:
        return False
    from . import lifecycle
    from .models import Offboarding

    # The reason is already the scrubbed sentence, which is what the declaration would turn it into, so running again changes nothing.
    row = lifecycle.pending(user) or Offboarding.objects.create(user=user, by=by, reason=scrub_text(), leaving_on=timezone.localdate())
    lifecycle.complete(row, None)
    return True


@transaction.atomic
def anonymise_person(user, reason, by, reason_code="officer", system=False, ledger=True):
    """Anonymise one person in every module: personal fields replaced by their rules, every row and all history kept. Returns the summary
    {"app.Model": rows changed}, an empty dict when nothing was left to change.

    Inputs: the person, a short reason in plain words (kept in the audit log: no personal details in it), and `by`, who does it.
    `reason_code` is the word that goes in the erasure ledger ("rights_request" for a rights request, "officer" otherwise); `system` and `ledger`
    are for `reapply_erasures` only: it re-applies a decision already made, so no officer is checked and no second ledger line is written.
    Raises PermissionDenied unless `by` is an active data protection officer, and never for their own account. Raises ValueError for a
    missing or long reason, and for the last active super admin. Raises `erasure_ledger.LedgerUnavailable` before anything changes when the
    ledger file cannot be written (an erasure that could be lost in a restore must not go ahead unseen). Runs inside one transaction, so a failure
    changes nothing. The account is switched off when it is on. The sealed folder takes the files (core/personal_files.py). Writes ONE audit
    entry, "Personal data anonymised for user #id", whose changes list the tables and field NAMES touched, never the values, and publishes
    `personal_data.anonymised` (user_id) after the commit. After the commit one line (account number, the day the account was made, date, reason code) is added to the
    erasure ledger. Safe to run twice.
    """
    reason = _clean_reason(reason)
    _check_allowed(user, by, system)
    if ledger:
        erasure_ledger.check_writable()
    was_active, was_anonymised = user.is_active, is_anonymised(user)
    summary = {}
    for module in registry.in_dependency_order():
        for label, count in module.anonymise_personal_data(user, reason, by).items():
            summary[label] = summary.get(label, 0) + count
    user.refresh_from_db()  # the stand-in address is in place, so nothing written from here on holds the old one
    _switch_off(user, by)
    audit.log("anonymise", user, summary=f"Personal data anonymised for user #{user.pk}", actor=by,
              changes={**audit.diff({"anonymised": was_anonymised, "is_active": was_active}, {"anonymised": True, "is_active": False}),
                       "reason": reason, "tables": touched_fields(summary), "rows": dict(sorted(summary.items()))})
    events.publish("personal_data.anonymised", user_id=user.pk)
    if ledger and not was_anonymised:
        transaction.on_commit(lambda: erasure_ledger.record_after_commit(user.pk, user.date_joined, reason_code))
    logger.info("Personal data anonymised for user #%s: %s rows in %s tables", user.pk, sum(summary.values()), len(summary))
    return summary
