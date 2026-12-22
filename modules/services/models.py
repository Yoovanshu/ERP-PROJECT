"""The Service Desk: one engine for every "please give me a document" request.

A new kind of request (NOC, character certificate...) is a new ServiceType row
in the office console, not new code. Each type points at a DocumentTemplate
(HTML with merge fields) and an approval chain (core.ApprovalPolicy).
Issued documents carry a serial number and a QR code that opens a public
verification page.
"""
from django.conf import settings
from django.db import models

from core.approvals import ApprovableMixin
from core.models import StoredFile, UUIDModel


class DocumentTemplate(UUIDModel):
    SIZES = [("A4", "A4 page"), ("CR80", "ID card (CR80)")]
    key = models.SlugField(unique=True, max_length=60)
    name = models.CharField(max_length=120)
    html = models.TextField(help_text="HTML with merge fields such as {{ student.full_name }} and {{ profile.fathers_name }}.")
    css = models.TextField(blank=True)
    page_size = models.CharField(max_length=6, choices=SIZES, default="A4")
    signatory_name = models.CharField(max_length=120, blank=True)
    signatory_designation = models.CharField(max_length=120, blank=True)
    signature_image = models.ForeignKey(StoredFile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    version = models.PositiveSmallIntegerField(default=1)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class ServiceType(UUIDModel):
    TONES = [("sky", "Sky"), ("bougainvillea", "Bougainvillea"), ("marigold", "Marigold"), ("neem", "Neem"), ("lilac", "Lilac")]
    key = models.SlugField(unique=True, max_length=60)
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=255, blank=True)
    icon = models.CharField(max_length=40, default="file-text")
    tone = models.CharField(max_length=20, choices=TONES, default="sky")
    eligible_types = models.ManyToManyField("academics.StudentType", blank=True, help_text="Leave empty for every student.")
    required_field_keys = models.JSONField(default=list, blank=True, help_text="Profile answers that must be verified first.")
    purposes = models.JSONField(default=list, blank=True, help_text='Choices shown to the student, e.g. ["Bank account", "Passport"].')
    questions = models.JSONField(default=list, blank=True, help_text='Extra questions for this request: [{"key": "organisation", "label": "Organisation", "type": "text"}]. '
                                 'Types: text, date, long. Answers reach the letter as {{ details.<key> }}.')
    template = models.ForeignKey(DocumentTemplate, null=True, blank=True, on_delete=models.SET_NULL, related_name="service_types")
    approval_policy = models.ForeignKey("core.ApprovalPolicy", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    target_days = models.PositiveSmallIntegerField(default=3, help_text="Working days the office aims to finish in.")
    auto_issue = models.BooleanField(default=False, help_text="Issue at once when the profile is verified (no human step).")
    collect_in_person = models.BooleanField(default=False, help_text="A signed paper copy must be collected from the office.")
    serial_prefix = models.CharField(max_length=20, default="FCB/DOC", help_text='e.g. "FCB/BON" gives FCB/BON/2026-27/0142.')
    validity_days = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Blank means it never expires.")
    fee = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name


class SerialCounter(models.Model):
    prefix = models.CharField(max_length=20)
    academic_year = models.CharField(max_length=10)
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("prefix", "academic_year")]

    def __str__(self):
        return f"{self.prefix}/{self.academic_year}: {self.last_number}"


class ServiceRequest(ApprovableMixin, UUIDModel):
    STATUSES = [
        ("submitted", "Submitted"),
        ("in_review", "In review"),
        ("returned", "Sent back"),
        ("approved", "Approved"),
        ("issuing", "Being prepared"),
        ("issued", "Issued"),
        ("ready_to_collect", "Ready to collect"),
        ("collected", "Collected"),
        ("rejected", "Not approved"),
        ("cancelled", "Cancelled"),
    ]
    # "issuing": approved, and the worker is making the PDF (FCB_ASYNC_TASKS). "returned" waits for the student.
    OPEN = {"submitted", "in_review", "approved", "issuing"}
    ref_no = models.CharField(max_length=20, unique=True)
    service_type = models.ForeignKey(ServiceType, on_delete=models.PROTECT, related_name="requests")
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="service_requests")
    purpose = models.CharField(max_length=160, blank=True)
    details = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=STATUSES, default="submitted")
    due_on = models.DateField(null=True, blank=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="assigned_requests")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)
    # The letter is made in the background: who it will be issued by, how many tries the worker has had, and why the last one failed (shown to the office).
    issuer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    issue_attempts = models.PositiveSmallIntegerField(default=0)
    issue_error = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "due_on"]), models.Index(fields=["status", "decided_at"])]

    def __str__(self):
        return f"{self.ref_no} {self.service_type.name}"

    def approval_scope(self):
        return {"programme": self.student.programme_id}

    def on_final_approval(self, actor):
        from . import services

        services.on_approved(self, actor)

    def on_rejected(self, actor, comment):
        from . import services

        services.on_closed(self, "rejected", actor, comment)

    def on_returned(self, actor, comment):
        from . import services

        services.on_closed(self, "returned", actor, comment)

    @property
    def colour(self):
        return self.service_type.tone

    @property
    def is_open(self):
        return self.status in self.OPEN


class IssuedDocument(UUIDModel):
    request = models.OneToOneField(ServiceRequest, null=True, blank=True, on_delete=models.SET_NULL, related_name="document")
    service_type = models.ForeignKey(ServiceType, null=True, blank=True, on_delete=models.SET_NULL, related_name="documents")
    template = models.ForeignKey(DocumentTemplate, null=True, blank=True, on_delete=models.SET_NULL, related_name="documents")
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="documents")
    title = models.CharField(max_length=120)
    serial_no = models.CharField(max_length=40, unique=True)
    file = models.ForeignKey(StoredFile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    verify_token = models.CharField(max_length=40, unique=True)
    snapshot = models.JSONField(default=dict, blank=True, help_text="What the verification page shows (name, programme, dates).")
    issued_at = models.DateTimeField(auto_now_add=True)
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    valid_until = models.DateField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoke_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-issued_at"]

    def __str__(self):
        return f"{self.serial_no} {self.title}"

    @property
    def is_valid(self):
        from django.utils import timezone

        if self.revoked_at:
            return False
        return not self.valid_until or self.valid_until >= timezone.localdate()


class LibraryCard(UUIDModel):
    STATUSES = [("active", "Active"), ("expired", "Expired"), ("lost", "Reported lost"), ("returned", "Returned")]
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="library_cards")
    card_no = models.CharField(max_length=30, unique=True)
    issued_on = models.DateField()
    valid_until = models.DateField()
    status = models.CharField(max_length=10, choices=STATUSES, default="active")
    document = models.ForeignKey(IssuedDocument, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-issued_on"]

    def __str__(self):
        return f"{self.card_no} ({self.student})"


class CardSheet(UUIDModel):
    """A print file of ID cards (A4 sheets of fronts, then backs) that the worker makes for the office, so a whole class never holds a web request.

    `selection` says what to print: {"student_ids": [...], "request_ids": [...], "fresh": bool}. The sheet for replacement requests lists their ids
    (those requests are "being prepared" until it is done); a plain sheet lists students. When done, `file` holds the PDF (a private file owned by the
    person who asked, opened by office staff only) and `cards` the number of cards. A sheet that could not be made stays "failed" with its reason,
    and nothing is deleted. See `services.process_card_sheets`.
    """

    KINDS = [("print", "Cards for students"), ("replacements", "Replacement cards")]
    STATUSES = [("queued", "Waiting"), ("done", "Ready"), ("failed", "Could not be made")]
    kind = models.CharField(max_length=14, choices=KINDS)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    selection = models.JSONField(default=dict)
    status = models.CharField(max_length=8, choices=STATUSES, default="queued")
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=255, blank=True)
    cards = models.PositiveSmallIntegerField(default=0)
    file = models.ForeignKey(StoredFile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "created_at"])]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.get_status_display().lower()}"
