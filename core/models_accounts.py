"""Tables for recovery codes and for the two requests that need two people: a two-step reset and a change of sign-in email.

They live in their own file to keep `models.py` short; `models.py` imports them, so Django sees them as part of core. Rows here are
never deleted: a code is used or retired, a request is decided, expired or cancelled, and each keeps its dates.
"""
from django.conf import settings
from django.db import models
from django.db.models import Q

from .models import UUIDModel


class RecoveryCode(UUIDModel):
    """One single-use code that lets a person past the two-step page when the phone is lost.

    Only a salted hash is stored (`code_hash`, made by Django's `make_password`), never the code. A code is `used_at` once it signs
    someone in, and `retired_at` when a newer set replaces it or two-step sign-in is reset or turned off. Rows are never deleted.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="recovery_codes")
    code_hash = models.CharField(max_length=255)
    used_at = models.DateTimeField(null=True, blank=True)
    retired_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["user", "used_at", "retired_at"])]

    def __str__(self):
        state = "used" if self.used_at else "retired" if self.retired_at else "unused"
        return f"Recovery code for {self.user_id} ({state})"


class AccountRequest(UUIDModel):
    """What a two-step reset and an email change share: who it is for, who asked and why, and the one decision by someone else.

    `decided_by` is the Dean or super admin who approved or turned it down (never the requester and never the person). A request
    that nobody decides before `expires_at` becomes `expired` and does nothing. `status` words: pending (waiting for a Dean or the
    super admin), approved, rejected (turned down), expired, cancelled, and, for an email change only, confirmed (the new address
    confirmed and the change was made).
    """

    STATUSES = [
        ("pending", "Waiting for a decision"),
        ("approved", "Approved"),
        ("confirmed", "Done"),
        ("rejected", "Turned down"),
        ("expired", "Expired"),
        ("cancelled", "Cancelled"),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="%(class)s_requests")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=STATUSES, default="pending")
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)
    expires_at = models.DateTimeField()

    class Meta:
        abstract = True
        ordering = ["-created_at"]

    open_statuses = ("pending",)  # the statuses in which the request is still going on (an email change also waits for the new address)

    @property
    def is_pending(self):
        return self.status == "pending"

    @property
    def is_open(self):
        """True while the request still waits for a decision or, for an email change, for the new address to confirm."""
        return self.status in self.open_statuses


class TwoStepReset(AccountRequest):
    """A request to turn off someone's two-step sign-in because they lost the phone and the recovery codes.

    Asked by the person themselves (at the two-step page) or by office staff after checking who they are. One other person, a Dean or
    the super admin, approves. Approval turns two-step off, retires every recovery code and every passkey, signs the person out
    everywhere and tells them. The password is not changed.
    """

    kind = "two-step"

    class Meta(AccountRequest.Meta):
        constraints = [models.UniqueConstraint(fields=["user"], condition=Q(status="pending"), name="one_pending_two_step_reset_each")]

    def __str__(self):
        return f"Two-step reset for {self.user_id} ({self.status})"


class EmailChange(AccountRequest):
    """A request to change the email someone signs in with.

    Asked by the person or by office staff; approved by a Dean or the super admin who is neither. After approval a confirmation link
    goes to the NEW address and a notice to the OLD one. The email changes only when the new address confirms (`confirmed_at`).
    `link_expires_at` is when that confirmation link stops working.
    """

    kind = "email"
    open_statuses = ("pending", "approved")

    old_email = models.EmailField()
    new_email = models.EmailField()
    confirmed_at = models.DateTimeField(null=True, blank=True)
    link_expires_at = models.DateTimeField(null=True, blank=True)

    class Meta(AccountRequest.Meta):
        constraints = [models.UniqueConstraint(fields=["user"], condition=Q(status__in=["pending", "approved"]), name="one_open_email_change_each")]

    def __str__(self):
        return f"Email change for {self.user_id} ({self.status})"
