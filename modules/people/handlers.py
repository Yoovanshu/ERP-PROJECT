"""Reactions to events published by other modules (see core/events.py)."""
from core import events

from . import services


@events.subscribe("account.email_changed")
def keep_directory_email_in_step(user_id):
    """A person's sign-in email changed (they confirmed the new address): the student, faculty or staff record linked to the account
    follows if it still holds the old address (see `services.follow_sign_in_email`). Safe to run twice."""
    services.follow_sign_in_email(user_id)
