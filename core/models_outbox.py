"""Two small tables for work done in the background: the queue of emails, and the lease that lets only one scheduled-jobs loop run.

They live in their own file so `models.py` does not grow, and are imported at the bottom of `models.py`, so Django finds them as part of the
`core` app. Nothing in `OutgoingEmail` is ever deleted: a sent email stays as the record that it was sent, a failed one stays with its reason
(see `core/outbox.py`). `JobLease` holds one row per kind of lease, rewritten in place (`core/leases.py`).
"""
from django.conf import settings
from django.db import models
from django.utils import timezone

from .models import UUIDModel


class OutgoingEmail(UUIDModel):
    """One email waiting to be sent, or already sent. `core.outbox.queue_email` writes the row; the worker (`manage.py run_worker`) sends it.

    `attempts` counts tries; a failed try waits until `next_attempt_at` (1, 5, 30 minutes... later) and `last_error` keeps the plain reason
    of the last failure. Past `EMAIL_MAX_ATTEMPTS` tries the row is marked failed and stays. `sensitive` marks an email that carries a one-time link: once it
    is sent, the worker replaces its body and html (`core.outbox.SCRUBBED_BODY`), so a database copy or a backup never holds a link that still works. `user` is the account the email is about, when
    it is known, so that anonymising that person also scrubs what was written to them. The address, subject and text are personal data
    (declared in `core/personal_declarations.py`, retention rule "notifications").
    """

    STATUSES = [
        ("queued", "Waiting to be sent"),
        ("sent", "Sent"),
        ("failed", "Failed"),
        ("skipped", "Not sent"),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    to_address = models.EmailField(max_length=254)
    subject = models.CharField(max_length=300)
    body = models.TextField()
    html = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default="queued")
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=255, blank=True)
    sensitive = models.BooleanField(
        default=False,
        help_text="The body holds a one-time link (welcome, password reset, email confirmation). After a successful send the body is replaced.",
    )

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["status", "next_attempt_at"])]

    def __str__(self):
        return f"Email {self.get_status_display().lower()}: {self.subject[:60]}"


class JobLease(models.Model):
    """The right to run something that must run in one place at a time (the scheduled jobs). One row per `name`.

    `holder` says who has it and `expires_at` when anyone else may take it. Rewritten in place and never deleted (`core/leases.py`)."""

    name = models.SlugField(primary_key=True, max_length=60)
    holder = models.CharField(max_length=120)
    expires_at = models.DateTimeField()
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.name}: {self.holder} until {self.expires_at:%H:%M:%S}"
