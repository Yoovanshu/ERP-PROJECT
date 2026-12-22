"""Reactions to events that concern passkeys.

`account.two_step_reset` (published with `user_id` when a two-step reset is approved) removes every passkey of that person, so a reset
leaves no way in that the approver did not see. The event may be published by code that is not in this branch yet; subscribing to an
event nobody publishes is harmless (core/events.py). The handler is safe to run twice: a removed passkey is skipped.
"""
import logging

from . import events, passkeys
from .models import User

logger = logging.getLogger("fcb.passkeys")


@events.subscribe("account.two_step_reset")
def retire_passkeys_after_two_step_reset(user_id=None, **kwargs):
    """Remove (retire) every active passkey of `user_id`. One audit entry per passkey, one email to the person. Nothing is deleted."""
    user = User.objects.filter(pk=user_id).first() if user_id is not None else None
    if user is None:
        logger.warning("account.two_step_reset arrived without a known user_id")
        return 0
    return passkeys.retire_all(user, reason="two-step reset")
