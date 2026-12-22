"""Tables for Privacy: the notice (one row per version), consent records, rights requests and nominees. Rules live in services.py and rights.py.

Nothing here is deleted. A notice is never edited (a new version is a new row), a consent is withdrawn by setting `withdrawn_at`, a request is
closed by its status, and a nominee is ended by setting `ended_at`.
"""
import datetime

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.models import UUIDModel

ACKNOWLEDGED = "privacy_notice_acknowledged"
HARD_LIMIT_DAYS = 90  # the longest the university may take to answer (rule 14, as understood; to confirm by the legal office)


class PrivacyNotice(UUIDModel):
    """One numbered version of the privacy notice. The text of a version never changes; only `is_current` moves to a newer one."""

    version = models.CharField(max_length=40, unique=True, help_text="For example draft-1 or 1.0. A consent record names the version the person saw.")
    title = models.CharField(max_length=160)
    body = models.TextField(help_text="The notice text. Headings start with #, bullets with -, tables use |, bold uses **. A link is the words in square brackets followed by the address in round brackets.")
    published_on = models.DateField(default=timezone.localdate)
    is_current = models.BooleanField(default=False, help_text="The version shown to people. Only one version is current.")
    is_draft = models.BooleanField(default=False, help_text="The university has not approved this text yet. Shown as a banner on the notice.")
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    FROZEN = ("version", "title", "body", "published_on", "is_draft")

    class Meta:
        ordering = ["-published_on", "-created_at"]
        constraints = [models.UniqueConstraint(fields=["is_current"], condition=Q(is_current=True), name="privacy_one_current_notice")]

    def __str__(self):
        return f"Privacy notice {self.version}"

    def save(self, *args, **kwargs):
        """A saved version may only change `is_current` (and `updated_at`). Anything else is refused: publish a new version instead."""
        if not self._state.adding:
            before = type(self).objects.filter(pk=self.pk).values(*self.FROZEN).first()
            if before is not None and any(before[name] != getattr(self, name) for name in self.FROZEN):
                raise ValueError("A published privacy notice is never edited. Publish a new version instead.")
        super().save(*args, **kwargs)


class ConsentRecord(UUIDModel):
    """One consent (or one acknowledgement of the notice) given by a person, with the notice version they saw. Never deleted.

    `purpose` is a key of `purposes.PURPOSES`, or ACKNOWLEDGED. Withdrawing sets `withdrawn_at`; giving the same consent again adds a new row.
    `how` is "page" (My data or the notice page), "form" (a paper or office form recorded by staff) or "guardian" (a parent or guardian agreed for
    a person under 18: `guardian_name` and `recorded_by` are filled in).
    """

    HOW = [("page", "On the page"), ("form", "On a form"), ("guardian", "By a parent or guardian")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="consent_records")
    purpose = models.CharField(max_length=40)
    notice_version = models.CharField(max_length=40)
    given_at = models.DateTimeField(default=timezone.now)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    how = models.CharField(max_length=10, choices=HOW, default="page")
    guardian_name = models.CharField(max_length=120, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-given_at"]
        indexes = [models.Index(fields=["user", "purpose"])]
        constraints = [models.UniqueConstraint(fields=["user", "purpose"], condition=Q(withdrawn_at__isnull=True) & ~Q(purpose=ACKNOWLEDGED),
                                               name="privacy_one_active_consent")]

    def __str__(self):
        return f"{self.purpose} ({self.notice_version})"

    @property
    def is_active(self):
        return self.withdrawn_at is None


class RightsRequest(UUIDModel):
    """A request about a person's own data (access, correction, erasure, a change of nominee, a complaint) with the date it must be answered by."""

    KINDS = [("access", "See my data"), ("correction", "Correct my data"), ("erasure", "Erase my data"), ("nomination", "Change my nominee"),
             ("grievance", "Complain about how my data is handled")]
    STATUSES = [("open", "Open"), ("in_progress", "In progress"), ("completed", "Done"), ("refused", "Not granted")]
    ref_no = models.CharField(max_length=24, unique=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="rights_requests")
    kind = models.CharField(max_length=12, choices=KINDS)
    details = models.TextField(blank=True, help_text="What the person wrote. Never copied into a log.")
    status = models.CharField(max_length=12, choices=STATUSES, default="open")
    received_at = models.DateTimeField(default=timezone.now)
    due_on = models.DateField(help_text="The date the university aims to answer by (RIGHTS_REQUEST_DAYS after it was received).")
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, help_text="The reply to the person, written by the officer.")
    reminded_at = models.DateTimeField(null=True, blank=True)
    routed_at = models.DateTimeField(null=True, blank=True, help_text="When a correction was sent to the office to make.")

    class Meta:
        ordering = ["due_on", "received_at"]
        indexes = [models.Index(fields=["status", "due_on"])]

    def __str__(self):
        return f"{self.ref_no} ({self.get_kind_display()})"

    @property
    def is_open(self):
        return self.status in ("open", "in_progress")

    @property
    def hard_limit_on(self):
        """The last day the university may take, whatever the target: 90 days after the request was received."""
        return timezone.localtime(self.received_at).date() + datetime.timedelta(days=HARD_LIMIT_DAYS)

    def days_left(self, today=None):
        """Days until the due date (negative when overdue)."""
        return (self.due_on - (today or timezone.localdate())).days

    def is_overdue(self, today=None):
        return self.is_open and self.days_left(today) < 0


class Nominee(UUIDModel):
    """The person a data principal names to use their rights if they die or cannot act (section 14). One current row; the history is kept."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="nominees")
    name = models.CharField(max_length=120)
    email = models.EmailField()
    named_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-named_at"]
        constraints = [models.UniqueConstraint(fields=["user"], condition=Q(ended_at__isnull=True), name="privacy_one_current_nominee")]

    def __str__(self):
        return f"Nominee of user {self.user_id}"

    @property
    def is_current(self):
        return self.ended_at is None
