"""The nominee (section 14 of the DPDP Act): a person the data principal names to use their rights if they die or cannot act.

One nominee is current at a time. Naming a new one ends the old one (`ended_at`); removing one ends it without naming another. Rows are never deleted,
so the history stays. The nominee does not get an account and cannot sign in: the officer checks a claim against the stored name and email

    current(user)                 the current nominee or None
    name_nominee(user, name, email)   name or change the nominee
    remove_nominee(user)          end the current nominee without naming another
    history(user)                 every nominee ever named, newest first
"""
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from core import audit

from .models import Nominee
from .services import PrivacyProblem


def current(user):
    """The person's current nominee, or None."""
    return Nominee.objects.filter(user=user, ended_at__isnull=True).first()


def history(user):
    """Every nominee the person has named, newest first (ended ones included)."""
    return Nominee.objects.filter(user=user).order_by("-named_at")


@transaction.atomic
def name_nominee(user, name, email):
    """Name a nominee, or change the nominee: the old one is ended and kept in the history. Returns the new `Nominee`.

    Raises PrivacyProblem for a missing name, an email that is not an address, a nominee who is the person themselves, or the same nominee again. Writes
    one audit entry that says a nominee was named, never the name or the address."""
    name, email = " ".join((name or "").split()), (email or "").strip().lower()
    if not name or len(name) > 120:
        raise PrivacyProblem("Write the nominee's full name, up to 120 characters.")
    try:
        validate_email(email)
    except ValidationError as problem:
        raise PrivacyProblem("Write the nominee's email address, for example name@example.com.") from problem
    if email == user.email.lower():
        raise PrivacyProblem("A nominee has to be somebody else. Write another person's email address.")
    old = current(user)
    if old and old.email.lower() == email and old.name == name:
        raise PrivacyProblem("That person is already your nominee.")
    if old:
        old.ended_at = timezone.now()
        old.save(update_fields=["ended_at", "updated_at"])
    row = Nominee.objects.create(user=user, name=name, email=email)
    audit.log("update" if old else "create", row, summary="Nominee " + ("changed" if old else "named"), actor=user,
              changes=audit.diff({"has_nominee": bool(old)}, {"has_nominee": True}))
    return row


@transaction.atomic
def remove_nominee(user):
    """End the current nominee without naming another. Returns the ended row, or None when there was none. Audited."""
    old = current(user)
    if old is None:
        return None
    old.ended_at = timezone.now()
    old.save(update_fields=["ended_at", "updated_at"])
    audit.log("update", old, summary="Nominee removed", actor=user, changes=audit.diff({"has_nominee": True}, {"has_nominee": False}))
    return old
