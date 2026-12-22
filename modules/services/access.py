"""Who may do what in the Service Desk (docs/security/permission-matrix.md).

- Office staff work the queue (take a request, issue a letter by hand, hand it over, withdraw a document, print cards), edit the letter
  templates, and edit everything about a kind of request EXCEPT its approval chain and its "issue at once" switch.
- The Dean decides at the Dean step of a chain (the approval engine checks that), reads the queue, and changes only the approval chain
  and the "issue at once" switch of a kind of request.
- The super admin does neither: it never opens office pages.
- Whoever asked for a document never approves or issues it (the engine checks approval; `services.issue_document` checks issuing).
"""
from django.core.exceptions import PermissionDenied

# The two settings of a kind of request that decide whether a human looks at a document before it is issued.
CHAIN_FIELDS = frozenset({"approval_policy", "auto_issue"})


def is_staff(user):
    """True for office staff."""
    return bool(user and user.is_authenticated and user.has_role("office_staff"))


def is_dean(user):
    """True for the Dean."""
    return bool(user and user.is_authenticated and user.has_role("dean"))


def can_work_requests(user):
    """Take a request, issue a letter by hand, mark it handed over, withdraw a document, print cards. Office staff only."""
    return is_staff(user)


def can_edit_templates(user):
    """Edit the wording of a letter template. Office staff only."""
    return is_staff(user)


def can_edit_chain(user):
    """Change the approval chain and the "issue at once" switch of a kind of request. The Dean only."""
    return is_dean(user)


def editable_type_fields(user, names):
    """Which of the form fields `names` this person may change on a kind of request.

    Office staff: every field except the chain and "issue at once". The Dean: only those two. Anyone else: none.
    """
    names, allowed = set(names), set()
    if is_staff(user):
        allowed |= names - CHAIN_FIELDS
    if is_dean(user):
        allowed |= names & CHAIN_FIELDS
    return allowed


def require_staff(user, message="Only office staff do this."):
    """Raise PermissionDenied unless the person is office staff."""
    if not is_staff(user):
        raise PermissionDenied(message)
