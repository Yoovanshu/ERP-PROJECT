"""Two tables for the life of an account: the queue of sign-in links, and the record of who has left.

They live in their own file so `models.py` does not grow, and are imported at the bottom of `models.py`, so Django finds them as
part of the `core` app. Nothing here is ever deleted: a link that is no longer needed is marked skipped, a leaving that is called off
is marked cancelled, and an account that comes back is marked switched on again (see `core/invitations.py` and `core/lifecycle.py`).
"""
from django.conf import settings
from django.db import models
from django.utils import timezone

from .models import UUIDModel


class Invitation(UUIDModel):
    """One request to email a person their sign-in link. The job in `core/invitations.py` sends the waiting ones a few at a time.

    `attempts` counts tries (a failed try is repeated until the cap in `INVITE_MAX_ATTEMPTS`), `last_error` keeps the plain reason of the
    last failure, and `source` says why it was asked for, for example "Student import of Sunday, 19 July 2026".
    """

    STATUSES = [
        ("queued", "Waiting to be sent"),
        ("sent", "Sent"),
        ("failed", "Failed"),
        ("skipped", "Not needed"),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="invitations")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    requested_at = models.DateTimeField(default=timezone.now)
    source = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default="queued", db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["requested_at"]
        indexes = [models.Index(fields=["status", "attempts", "requested_at"])]

    def __str__(self):
        return f"Sign-in link for {self.user}: {self.get_status_display().lower()}"


class Offboarding(UUIDModel):
    """The record that a person has left (or will leave on a date): their account is switched off and every role ended.

    `done_at` is empty while the leaving is only scheduled. `cancelled_at` is set when the office called it off, or when it could
    not be done on its day (`note` says why). `reactivated_at` is set when the account was switched on again. `roles_ended` lists the
    roles that were ended, as role keys. Marks, attendance, letters and every other record of the person stay where they are.
    """

    SOURCES = [("manual", "The office"), ("graduation", "Course completed")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="offboardings")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    reason = models.CharField(max_length=255)
    leaving_on = models.DateField()
    source = models.CharField(max_length=12, choices=SOURCES, default="manual")
    done_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    reactivated_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=255, blank=True)
    roles_ended = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-leaving_on", "-created_at"]
        indexes = [models.Index(fields=["done_at", "cancelled_at", "leaving_on"])]

    def __str__(self):
        return f"{self.user} leaving on {self.leaving_on:%d %b %Y} ({self.state})"

    @property
    def state(self):
        """"cancelled", "done" or "scheduled". A done leaving that was reversed still says "done"; `reactivated_at` tells the rest."""
        if self.cancelled_at:
            return "cancelled"
        return "done" if self.done_at else "scheduled"
