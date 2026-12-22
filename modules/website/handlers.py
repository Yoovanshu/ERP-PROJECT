"""Reactions to events published by other modules (see core/events.py)."""
from core import events

from . import editors


@events.subscribe("role.changed")
def keep_editor_group_in_step(user_id, role):
    """A person gained or lost a role: when it is `website_editor` or `super_admin`, their membership of the Wagtail group
    "Website editors" follows (see editors.py). Safe to run twice."""
    if role in editors.EDITOR_ROLES:
        editors.sync_user(user_id)
