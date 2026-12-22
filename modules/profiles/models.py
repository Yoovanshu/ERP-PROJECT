"""The Profile Builder: student data forms the office designs in the browser.

    FormSchema (one per audience and version)  ->  FormSection  ->  FormField
    FormResponse (one per student per schema)  keeps answers as {field_key: value}

Fields have permanent keys (blood_group, fathers_name). Certificates, ID cards
and exports refer to keys, so renaming a label never breaks a document.
Fields are never deleted, only retired, so old answers stay readable.
Restricted answers (category, disability, Aadhaar, bank) are encrypted.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone

from core.crypto import decrypt_json, encrypt_json
from core.models import StoredFile, UUIDModel


class FormSchema(UUIDModel):
    STATUSES = [("draft", "Draft"), ("published", "Published"), ("retired", "Retired")]
    name = models.CharField(max_length=120, help_text='e.g. "MBA profile 2026".')
    lineage = models.SlugField(max_length=80, help_text="Same for every version of this form.")
    version = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=10, choices=STATUSES, default="draft")
    description = models.TextField(blank=True)
    audience_types = models.ManyToManyField("academics.StudentType", blank=True, related_name="form_schemas")
    audience_programmes = models.ManyToManyField("academics.Programme", blank=True, related_name="form_schemas",
                                                 help_text="Optional: limit to these programmes.")
    consent_text = models.TextField(blank=True, help_text="Shown before the form: what is collected, why, who sees it, how long it is kept.")
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["lineage", "-version"]
        unique_together = [("lineage", "version")]

    def __str__(self):
        return f"{self.name} (v{self.version})"

    def fields(self, include_retired=False):
        rows = FormField.objects.filter(section__schema=self).select_related("section").order_by("section__order", "order")
        return rows if include_retired else rows.filter(retired=False)


class FormSection(UUIDModel):
    schema = models.ForeignKey(FormSchema, on_delete=models.CASCADE, related_name="sections")
    title = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order"]

    def __str__(self):
        return self.title


class FormField(UUIDModel):
    TYPES = [
        ("text", "Short text"),
        ("textarea", "Long text"),
        ("number", "Number"),
        ("date", "Date"),
        ("email", "Email"),
        ("phone", "Phone"),
        ("choice", "Single choice"),
        ("multichoice", "Multiple choice"),
        ("boolean", "Yes or no"),
        ("file", "File upload"),
        ("photo", "Photo"),
        ("address", "Address"),
        ("table", "Repeating table"),
        ("signature", "Signature"),
    ]
    section = models.ForeignKey(FormSection, on_delete=models.CASCADE, related_name="fields")
    key = models.SlugField(max_length=60, help_text="Permanent machine name, e.g. blood_group. Never change it after publishing.")
    label = models.CharField(max_length=160)
    help_text = models.CharField(max_length=255, blank=True)
    placeholder = models.CharField(max_length=120, blank=True)
    field_type = models.CharField(max_length=12, choices=TYPES, default="text")
    required = models.BooleanField(default=False)
    options = models.JSONField(default=list, blank=True, help_text="Choices, or for tables the column names.")
    validation = models.JSONField(default=dict, blank=True, help_text='e.g. {"min_length": 2, "max": 100, "pattern": "^[0-9]{6}$"}.')
    visible_if = models.JSONField(default=dict, blank=True, help_text='Show only when another answer matches, e.g. {"field": "hostel_resident", "equals": "Yes"}.')
    restricted = models.BooleanField(default=False, help_text="Encrypted; only named office roles can see it; every view is logged.")
    lock_after_verify = models.BooleanField(default=True, help_text="After verification, changes need an approved change request.")
    applies_to_types = models.JSONField(default=list, blank=True, help_text='Student type keys, e.g. ["MBA", "MCOM"]. Empty means all.')
    purpose = models.CharField(max_length=160, blank=True, help_text="Which process uses this answer (required by the data protection notice).")
    order = models.PositiveSmallIntegerField(default=0)
    retired = models.BooleanField(default=False)

    class Meta:
        ordering = ["section__order", "order"]

    def __str__(self):
        return f"{self.label} ({self.key})"


class FormResponse(UUIDModel):
    STATUSES = [
        ("draft", "Draft"),
        ("submitted", "Submitted"),
        ("needs_correction", "Needs correction"),
        ("verified", "Verified"),
    ]
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="form_responses")
    schema = models.ForeignKey(FormSchema, on_delete=models.PROTECT, related_name="responses")
    data = models.JSONField(default=dict, blank=True)
    restricted_blob = models.TextField(blank=True, help_text="Encrypted answers to restricted fields.")
    status = models.CharField(max_length=20, choices=STATUSES, default="draft")
    progress = models.PositiveSmallIntegerField(default=0, help_text="Percent of required questions answered.")
    consent_given_at = models.DateTimeField(null=True, blank=True)
    consent_notice_version = models.CharField(max_length=40, blank=True, help_text="The version of the privacy notice that was current when the student pressed the consent button. \"before-notice\" for a consent given before notices had versions.")
    submitted_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    verified_at = models.DateTimeField(null=True, blank=True)
    office_comment = models.TextField(blank=True)

    class Meta:
        ordering = ["-updated_at"]
        unique_together = [("student", "schema")]
        indexes = [models.Index(fields=["status", "submitted_at"])]  # the office counts what waits for verification on every page, and shows the oldest

    def __str__(self):
        return f"{self.student} / {self.schema}"

    @property
    def restricted_data(self):
        """The restricted answers in clear ({} when there are none). Raises core.crypto.UnreadableData when answers are stored but no configured key
        opens them, instead of returning {}: every writer reads this, changes it and saves it, so an empty answer here would overwrite the real ones."""
        return decrypt_json(self.restricted_blob, strict=True)

    def set_restricted(self, values):
        self.restricted_blob = encrypt_json(values)

    @property
    def is_locked(self):
        return self.status == "verified"

    def value(self, key, default=""):
        return self.data.get(key, default)


class FormResponseRevision(UUIDModel):
    response = models.ForeignKey(FormResponse, on_delete=models.CASCADE, related_name="revisions")
    data_before = models.JSONField(default=dict)
    data_after = models.JSONField(default=dict)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField(max_length=160, blank=True)

    class Meta:
        ordering = ["-created_at"]


class FieldChangeRequest(UUIDModel):
    STATUSES = [("pending", "Pending"), ("approved", "Approved"), ("rejected", "Rejected")]
    response = models.ForeignKey(FormResponse, on_delete=models.CASCADE, related_name="change_requests")
    field_key = models.SlugField(max_length=60)
    old_value = models.JSONField(null=True, blank=True, help_text="The answer before. For a restricted question this is encrypted text, never the answer in clear.")
    new_value = models.JSONField(null=True, blank=True, help_text="The answer asked for. Encrypted text for a restricted question.")
    restricted = models.BooleanField(default=False, help_text="Both values are encrypted. They are shown only through the audited reveal step.")
    reason = models.TextField()
    evidence = models.ForeignKey(StoredFile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=10, choices=STATUSES, default="pending")
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Change {self.field_key} for {self.response.student}"

    def values(self):
        """(old, new) answers in clear. Only the reveal step (restricted.reveal_change) and the approval write path call this."""
        if not self.restricted:
            return self.old_value, self.new_value
        return (decrypt_json(self.old_value or "", strict=True).get("value"), decrypt_json(self.new_value or "", strict=True).get("value"))

    def decide(self, user, approve):
        self.status = "approved" if approve else "rejected"
        self.decided_by = user
        self.decided_at = timezone.now()
