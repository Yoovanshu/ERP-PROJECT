"""Who may change what in Fees (docs/security/permission-matrix.md).

Office staff change fee schedules and records and ask for waivers. The Dean reads everything and decides waivers. Nobody else
(and not the super admin, who never opens office pages) changes a fee. Students see and change only their own records, which the
student pages check by owner.
"""
from django.core.exceptions import PermissionDenied

WRITERS = ("office_staff",)


def can_write(user):
    """True for office staff: they create and edit fees, check proofs, and ask for waivers."""
    return bool(user and user.is_authenticated and user.has_role(*WRITERS))


def require_write(user):
    """Raise PermissionDenied unless `can_write(user)`."""
    if not can_write(user):
        raise PermissionDenied("Only office staff change fees. The Dean decides waivers.")
