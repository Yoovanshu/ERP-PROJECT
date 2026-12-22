"""Who may do what with timetables. The rule is docs/security/permission-matrix.md; this file is where the code keeps it.

| Person | Drafts | Publishes | The published timetable and its dated classes |
|---|---|---|---|
| Programme coordinator | creates and edits drafts for their own programmes, sees only those drafts | never | reads their programmes' classes |
| Office staff | every draft (a draft with no programme is theirs alone) | yes, the only ones who do | moves or cancels any class, adds an extra class |
| The Dean | reads every draft | never | reads |
| Teacher of a group | no | no | moves or cancels only their own class (assigned to the group) |
| Anyone else, the super admin included | no | no | no |

A draft built by a coordinator holds only the classes of that coordinator's programme. Publishing it replaces only that programme's classes.
"""
from core.permissions import is_office
from modules.academics import access
from modules.academics.models import TeachingGroup


def is_office_staff(user):
    return access.is_office_staff(user)


def coordinator_programmes(user):
    """The programmes this person coordinates now, as a set of text ids."""
    return access.coordinator_programmes(user)


def can_create_draft(user, programme=None):
    """Office staff may start any draft. A coordinator may start a draft for one of their own programmes, and only for one."""
    if is_office_staff(user):
        return True
    return programme is not None and str(programme.pk) in coordinator_programmes(user)


def can_see_version(user, version):
    """Office staff and the Dean see every version. A coordinator sees the published and old versions (their programmes' classes only)
    and the drafts of their own programmes, never another programme's draft or a whole-department draft."""
    if is_office(user):
        return True
    if version.status != "draft":
        return bool(coordinator_programmes(user))
    return bool(version.programme_id) and str(version.programme_id) in coordinator_programmes(user)


def can_edit_draft(user, version):
    """Office staff edit every draft. A coordinator edits drafts of their own programmes. Nobody edits a published or old version."""
    if version.status != "draft":
        return False
    if is_office_staff(user):
        return True
    return bool(version.programme_id) and str(version.programme_id) in coordinator_programmes(user)


def can_publish(user):
    """Only office staff fill a draft automatically or publish it."""
    return is_office_staff(user)


def editable_groups(user, version):
    """The teaching groups this person may place in this draft: those of the draft's programme, or any group of the term for a
    whole-department draft (office staff only)."""
    rows = TeachingGroup.objects.filter(offering__term=version.term).select_related("offering__course", "offering__programme")
    if version.programme_id:
        return rows.filter(offering__programme_id=version.programme_id) if can_edit_draft(user, version) else rows.none()
    return rows if is_office_staff(user) else rows.none()


def visible_programmes(user):
    """None when the person sees every programme's classes (office staff, the Dean); else the set of programme ids they coordinate."""
    return None if is_office(user) else coordinator_programmes(user)


def can_change_class(user, session):
    """Moving or cancelling one dated class: office staff for any class, a teacher for a class of a group they are assigned to."""
    return is_office_staff(user) or access.teaches_group(user, session.group)


def can_add_extra(user, group):
    """An extra class: office staff for any group, a teacher for a group they are assigned to."""
    return is_office_staff(user) or access.teaches_group(user, group)
