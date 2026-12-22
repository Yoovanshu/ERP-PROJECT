"""Who may do what with elective windows. The rule is docs/security/permission-matrix.md; this file is where the code keeps it.

| Person | Reads a window | Creates, edits, opens, closes, allocates, moves, publishes |
|---|---|---|
| Programme coordinator | windows of their programmes | windows of their programmes, for batches of their programmes |
| Office staff | every window | every window, including shared ones that belong to no programme |
| The Dean | every window | never |
| A student | their own preferences and results (pages in `views.py`) | never |
| Anyone else, the super admin included | nothing | never |

Publishing a window puts students into teaching groups, which gives their teachers the rosters, so it is a change to who is in a class.
A window with no programme (a shared elective) belongs to the office alone.
"""
from core.permissions import is_office
from modules.academics import access


def coordinator_programmes(user):
    """The programmes this person coordinates now, as a set of text ids."""
    return access.coordinator_programmes(user)


def can_manage(user, window):
    """True for office staff, and for the coordinator of the window's programme. Never for the Dean."""
    if access.is_office_staff(user):
        return True
    return bool(window.programme_id) and str(window.programme_id) in coordinator_programmes(user)


def can_view(user, window):
    """True for everyone who may manage the window, and for the Dean."""
    return is_office(user) or can_manage(user, window)


def can_create(user):
    """True for office staff, and for anyone who coordinates at least one programme."""
    return access.is_office_staff(user) or bool(coordinator_programmes(user))


def limited_to_programmes(user):
    """None when the person may use every programme (office staff); else the set of programme ids they coordinate."""
    return None if access.is_office_staff(user) else coordinator_programmes(user)
