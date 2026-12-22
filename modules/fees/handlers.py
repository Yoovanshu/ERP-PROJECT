"""Reactions to events published by other modules (see core/events.py), and who may open a fee payment proof (core/files.py)."""
from core import files


@files.access_rule
def office_staff_open_payment_proofs(user, stored_file):
    """A fee payment proof (receipt): the student who uploaded it (the owner) and office staff, who verify it. Nobody else:
    not the Dean, not the platform admin. Returns the fee record, so the audit row says which one."""
    if not user.has_role("office_staff"):
        return False
    from .models import FeeRecord

    return FeeRecord.objects.filter(receipt=stored_file).first() or False
