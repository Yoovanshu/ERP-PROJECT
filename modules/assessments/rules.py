"""Who may do what with internal marks. The rule is docs/security/permission-matrix.md; this file is where the code keeps it.

| Person | Enters marks | Sets components | Releases marks | Locks and unlocks | Reads |
|---|---|---|---|---|---|
| Teacher of a group (instructor, co-instructor, tutor) | that group's students | no | no | no | their groups, drafts included |
| Instructor or co-instructor of a group | that group's students | yes, for the course | that group's marks only | no | their groups, drafts included |
| Programme coordinator | never | no | no | courses of their programmes | their programmes, drafts included |
| Office staff, the Dean | never | no | no | no | released marks only (office staff also export them) |
| Anyone else, the super admin included | no | no | no | no | nothing |

A person who is both a teacher and a coordinator has both sets of rights, each for what it covers: the coordinator side never enters marks.
Every function takes the signed-in person and returns True or False. Services raise `PermissionDenied` when one of them says no.
"""
from core.permissions import is_office
from modules.academics import access


def teaches(user, offering):
    """True for anyone assigned to a group of the course in any teaching role."""
    return access.teaches_offering(user, offering)


def coordinates(user, offering):
    """True for the coordinator of a programme the course belongs to."""
    return access.coordinates_offering(user, offering)


def can_open(user, offering):
    """May this person open the course page at all (teachers, coordinators in scope, office staff and the Dean)?"""
    return teaches(user, offering) or coordinates(user, offering) or is_office(user)


def sees_draft_marks(user, offering):
    """Marks that are entered but not yet released are seen only by the teachers of the course and its coordinators."""
    return teaches(user, offering) or coordinates(user, offering)


def can_set_components(user, offering):
    """Only an instructor (or co-instructor) of at least one group of the course sets its components."""
    return access.instructs_offering(user, offering)


def can_enter(user, group):
    """Marks of a group's students are entered by the teachers of that group, nobody else."""
    return access.teaches_group(user, group)


def can_release(user, group):
    """A group's marks are released by the instructor (or co-instructor) of that group. A tutor cannot."""
    return access.instructs_group(user, group)


def can_lock(user, offering):
    """Marks are locked and unlocked by the coordinator of a programme the course belongs to, and by nobody else."""
    return coordinates(user, offering)


def can_export(user, offering):
    """The Excel sheet: office staff (released marks only), the teachers of the course and its coordinators. Not the Dean."""
    return access.is_office_staff(user) or sees_draft_marks(user, offering)
