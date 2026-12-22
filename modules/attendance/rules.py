"""Who may do what with attendance. The rule is docs/security/permission-matrix.md; this file is where the code keeps it.

| Person | Marks a register and changes it inside the edit window | Reopens a register | Reads registers | Reads summaries and shortage lists |
|---|---|---|---|---|
| Teacher assigned to the group | yes | no | their groups | their groups |
| Programme coordinator | never | yes, for a class of their programmes | their programmes | their programmes |
| Office staff, the Dean | never | no | no | yes, every programme |
| Anyone else, the super admin included | no | no | no | no |

Leave requests are decided by the programme coordinator of the student's programme (through the approval chain "leave"), and read by
office staff and the Dean. Only the teaching assignment makes someone the teacher of a class: a name left on an old dated class does not.
"""
from modules.academics import access


def teaches(user, session):
    """True when the person is assigned to the session's teaching group."""
    return access.teaches_group(user, session.group)


def coordinates(user, session):
    """True when the person coordinates a programme the session's group belongs to."""
    return access.coordinates_group(user, session.group)


def coordinates_group(user, group):
    """True when the person coordinates a programme this teaching group belongs to."""
    return access.coordinates_group(user, group)


def can_open_register(user, session):
    """May this person open the register page? The teachers of the class, and the coordinator of its programme. Not the office."""
    return teaches(user, session) or coordinates(user, session)


def can_reopen(user, session):
    """The programme coordinator reopens a register for its teacher. Nobody else does, and nobody reopens the register of a class they
    teach themselves (another coordinator must), so a person never gives themselves more time."""
    return coordinates(user, session) and not teaches(user, session)
