"""One-time links for new accounts and for a new sign-in email.

Django's password reset token is a signed timestamp plus a hash of the account's state. Two more kinds are made here from the same
parts, each with its own `key_salt`, so a link made for one purpose is never accepted for another: a password reset link does not
open the welcome page, and a welcome link does not reset a password.

    invite_tokens.make_token(user)              the welcome link (core.services.invite_link)
    invite_tokens.check_token(user, token)      True while it is the newest link, unused and younger than INVITE_LINK_DAYS
    email_change_tokens.make_token(change)      the link sent to the NEW address of an approved EmailChange
    email_change_tokens.check_token(change, t)  True once, for that change only, younger than EMAIL_CHANGE_LINK_DAYS

Django's own `check_token` always uses `PASSWORD_RESET_TIMEOUT`; these two check their own lifetime instead.
"""
from django.conf import settings
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.utils.crypto import constant_time_compare
from django.utils.http import base36_to_int


class _Generator(PasswordResetTokenGenerator):
    """A token generator whose lifetime in days is read from the setting named in `days_setting`."""

    days_setting = ""

    @property
    def lifetime(self):
        """Seconds a link stays valid."""
        return int(getattr(settings, self.days_setting)) * 24 * 3600

    def check_token(self, subject, token):
        """True when `token` was made for `subject` (with the current state of `subject`) and is not older than the lifetime."""
        if not (subject and token):
            return False
        try:
            ts_b36, _ = token.split("-")
            ts = base36_to_int(ts_b36)
        except ValueError:
            return False
        for secret in [self.secret, *self.secret_fallbacks]:
            if constant_time_compare(self._make_token_with_timestamp(subject, ts, secret), token):
                break
        else:
            return False
        return (self._num_seconds(self._now()) - ts) <= self.lifetime


class InviteTokenGenerator(_Generator):
    """The welcome link of a new account. Valid for INVITE_LINK_DAYS (7), once, and only while it is the newest one sent.

    The hash holds the account's password hash (so choosing a password ends the link), its last sign-in (so does signing in), its
    email, and `User.invite_version`, which every send raises (so an older link stops working when a newer one is sent).
    """

    key_salt = "core.invite"
    days_setting = "INVITE_LINK_DAYS"

    def _make_hash_value(self, user, timestamp):
        return f"{super()._make_hash_value(user, timestamp)}:invite:{user.invite_version}"


class EmailChangeTokenGenerator(_Generator):
    """The confirmation link for a new sign-in email, made for one approved `EmailChange` (not for the account).

    The hash holds the change's id, the account, the new address and the change's status, so the link works for that change only
    and stops the moment the change is confirmed, cancelled or expired (the status changes). Valid for EMAIL_CHANGE_LINK_DAYS (3).
    """

    key_salt = "core.email_change"
    days_setting = "EMAIL_CHANGE_LINK_DAYS"

    def _make_hash_value(self, change, timestamp):
        decided = change.decided_at.replace(microsecond=0, tzinfo=None).isoformat() if change.decided_at else ""
        return f"{change.pk}:{change.user_id}:{change.new_email}:{change.status}:{decided}:{timestamp}"


invite_tokens = InviteTokenGenerator()
email_change_tokens = EmailChangeTokenGenerator()
