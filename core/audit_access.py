"""Which audit rows a person may read: the log keeps every row, but a few kinds of row are shown only to the roles that may read the record itself.

A conduct complaint, a rights request about a person's own data, a nominee or a consent is private to the people who handle it. The
audit page and the page of a person (Settings, People) are open to office staff, the Dean and the platform administrator, so they must
not show who filed a complaint or asked for erasure. The rows stay in the log, in order and in the hash chain; they are only left out of
what these readers are shown. `visible_events` is the one place that decides.

The list is by object type (the model's label), because the log does not keep the kind of grievance or request any more: summaries name
the reference number and never the category or kind. `core/tests/test_audit_hidden_rows.py` checks that every name here is a real model.
"""
from django.db.models import Q

# object type -> the roles that may read rows about it. Every role is judged by what it holds today (`user.has_role`).
READERS = {
    "grievance.Grievance": ("dean", "grievance_committee"),
    "grievance.GrievanceMessage": ("dean", "grievance_committee"),
    "grievance.EthicsApplication": ("dean", "ethics_committee"),
    "privacy.RightsRequest": ("data_protection_officer",),
    "privacy.Nominee": ("data_protection_officer",),
    "privacy.ConsentRecord": ("data_protection_officer",),
}


def hidden_types(user):
    """The object types whose audit rows this person may not read, as a sorted list."""
    return sorted(label for label, keys in READERS.items() if not (user and user.is_authenticated and user.has_role(*keys)))


def visible_events(user, rows):
    """`rows` (a queryset of AuditEvent) without the rows this person may not read. Nothing is removed from the log."""
    hidden = hidden_types(user)
    return rows.exclude(Q(object_type__in=hidden)) if hidden else rows
