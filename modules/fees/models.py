"""Fee and exam form tracking. DU collects the money on its own portals, so this
module tracks who has paid and filled forms; it never takes payments.

A FeeSchedule is one amount due by one date for a programme (or one batch) in a term.
Publishing it creates one FeeRecord per student. Students add their payment details and
receipt; the office checks them. ExamSession and ExamRegistration track exam forms and
admit cards for a term.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone

from core.approvals import ApprovableMixin
from core.models import StoredFile, UUIDModel


class FeeHead(UUIDModel):
    KINDS = [("programme", "Programme fee"), ("examination", "Examination fee"), ("hostel", "Hostel"), ("other", "Other")]
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=15, choices=KINDS, default="programme")
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name


class FeeSchedule(UUIDModel):
    fee_head = models.ForeignKey(FeeHead, on_delete=models.PROTECT, related_name="schedules")
    label = models.CharField(max_length=120, blank=True, help_text='What students see, e.g. "Semester III fee".')
    programme = models.ForeignKey("academics.Programme", on_delete=models.CASCADE, related_name="fee_schedules")
    batch = models.ForeignKey("academics.Batch", null=True, blank=True, on_delete=models.CASCADE, related_name="fee_schedules",
                              help_text="Leave empty for every batch of the programme.")
    term = models.ForeignKey("academics.Term", on_delete=models.PROTECT, related_name="fee_schedules")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    due_on = models.DateField()
    payment_url = models.URLField(blank=True, help_text="Where students pay (the University's portal).")
    note = models.CharField(max_length=200, blank=True)
    is_demo = models.BooleanField(default=False, help_text="Placeholder amount until the published fee structure is entered.")
    published_at = models.DateTimeField(null=True, blank=True)
    last_reminded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["due_on", "programme__order"]

    def __str__(self):
        return f"{self.title}, {self.batch or self.programme.short_name}"

    @property
    def title(self):
        return self.label or f"{self.fee_head.name}, {self.term.label}"

    @property
    def audience(self):
        return str(self.batch) if self.batch_id else f"{self.programme.short_name}, every batch"

    @property
    def is_past_due(self):
        return self.due_on < timezone.localdate()


class FeeRecord(UUIDModel):
    STATUSES = [
        ("pending", "Not paid yet"),
        ("submitted", "Waiting for check"),
        ("verified", "Paid"),
        ("rejected", "Proof not accepted"),
        ("waived", "Waived"),
        ("waiver_requested", "Waiver requested"),
    ]
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="fee_records")
    schedule = models.ForeignKey(FeeSchedule, on_delete=models.CASCADE, related_name="records")
    amount_paid = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    paid_on = models.DateField(null=True, blank=True)
    txn_ref = models.CharField("Transaction reference", max_length=80, blank=True)
    receipt = models.ForeignKey(StoredFile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=20, choices=STATUSES, default="pending")
    submitted_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    verified_at = models.DateTimeField(null=True, blank=True)
    office_note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["schedule__due_on"]
        unique_together = [("student", "schedule")]
        indexes = [models.Index(fields=["status"])]

    def __str__(self):
        return f"{self.student}: {self.schedule} ({self.get_status_display()})"

    @property
    def is_overdue(self):
        return self.status in {"pending", "rejected"} and self.schedule.due_on < timezone.localdate()

    @property
    def is_open(self):
        return self.status in {"pending", "rejected"}

    @property
    def state(self):
        """Status for chips, with "overdue" in place of "pending" after the due date."""
        return "overdue" if self.is_overdue else self.status

    @property
    def amount_differs(self):
        return self.amount_paid is not None and self.amount_paid != self.schedule.amount


class FeeWaiver(ApprovableMixin, UUIDModel):
    """A request to waive one student's fee. Office staff ask; the Dean decides through the approval chain "fee-waiver".

    While it waits the record shows "waiver requested". When it is not approved the record goes back to the status it had
    (`previous_status`). The person who asked can never decide it (core.approvals keeps that rule for every request).
    """

    STATUSES = [("pending", "Waiting for the Dean"), ("approved", "Approved"), ("rejected", "Not approved"), ("returned", "Sent back")]
    record = models.ForeignKey(FeeRecord, on_delete=models.PROTECT, related_name="waivers")
    reason = models.TextField()
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=10, choices=STATUSES, default="pending")
    previous_status = models.CharField(max_length=20, help_text="The record's status before the request, restored if it is not approved.")
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Waiver for {self.record}"

    def approval_parties(self):
        """The person who asked and the student the fee belongs to never decide the waiver."""
        found = {self.requested_by_id}
        if self.record.student.user_id:
            found.add(self.record.student.user_id)
        return found

    def on_final_approval(self, actor):
        from . import waivers

        waivers.approved(self, actor)

    def on_rejected(self, actor, comment):
        from . import waivers

        waivers.closed(self, "rejected", actor, comment)

    def on_returned(self, actor, comment):
        from . import waivers

        waivers.closed(self, "returned", actor, comment)


class ExamSession(UUIDModel):
    """One University examination round, e.g. "November-December 2026" for the odd semester."""

    term = models.ForeignKey("academics.Term", on_delete=models.PROTECT, related_name="exam_sessions")
    label = models.CharField(max_length=80, help_text='e.g. "November-December 2026".')
    form_due_on = models.DateField(null=True, blank=True, help_text="Last date for the examination form.")
    portal_url = models.URLField(blank=True, help_text="The University examination portal or its notice.")
    programmes = models.ManyToManyField("academics.Programme", blank=True, help_text="Leave empty for every programme.")
    is_open = models.BooleanField(default=True)

    class Meta:
        ordering = ["-term__starts_on", "label"]

    def __str__(self):
        return self.label


class ExamRegistration(UUIDModel):
    session = models.ForeignKey(ExamSession, on_delete=models.CASCADE, related_name="registrations")
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="exam_registrations")
    form_submitted = models.BooleanField(default=False)
    form_submitted_at = models.DateTimeField(null=True, blank=True)
    admit_card_received = models.BooleanField(default=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        unique_together = [("session", "student")]
        ordering = ["student__full_name"]

    def __str__(self):
        return f"{self.student} {self.session}"
