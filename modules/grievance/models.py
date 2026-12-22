"""Grievances (public or signed-in, optionally anonymous) and research ethics applications."""
from django.conf import settings
from django.db import models

from core.models import StoredFile, UUIDModel


class Grievance(UUIDModel):
    CATEGORIES = [
        ("academic", "Teaching and courses"),
        ("examination", "Examinations and results"),
        ("administrative", "Office and documents"),
        ("infrastructure", "Rooms and facilities"),
        ("conduct", "Conduct or harassment"),
        ("other", "Something else"),
    ]
    STATUSES = [("open", "Received"), ("in_progress", "Being looked into"), ("resolved", "Resolved"), ("closed", "Closed")]
    ticket_no = models.CharField(max_length=20, unique=True)
    access_code = models.CharField(max_length=128, blank=True, help_text="A salted hash of the code that, with the ticket number, lets the person track it without signing in. The code itself is shown once.")
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="grievances")
    is_anonymous = models.BooleanField(default=False)
    name = models.CharField(max_length=120, blank=True)
    contact_email = models.EmailField(blank=True)
    category = models.CharField(max_length=20, choices=CATEGORIES, default="other")
    subject = models.CharField(max_length=160)
    description = models.TextField()
    attachment = models.ForeignKey(StoredFile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=12, choices=STATUSES, default="open")
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="assigned_grievances")
    due_on = models.DateField(null=True, blank=True)
    resolution = models.TextField(blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    escalated_at = models.DateTimeField(null=True, blank=True, help_text="When the Dean was told it was overdue.")

    SENSITIVE = {"conduct"}  # only the grievance committee and the Dean see these
    LOOKS = {  # category -> icon, colour, what it covers (shown on the form)
        "academic": ("book-open", "sky", "Classes, teaching, courses, electives"),
        "examination": ("clipboard-list", "marigold", "Internal marks, results, exam forms"),
        "administrative": ("file-text", "lilac", "Certificates, fees, office work"),
        "infrastructure": ("building", "neem", "Rooms, Wi-Fi, washrooms, library"),
        "conduct": ("shield", "bougainvillea", "Harassment, discrimination, ragging. Only the committee and the Dean see it"),
        "other": ("message-square", "sky", "Anything else"),
    }

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.ticket_no} {self.subject}"

    @property
    def icon(self):
        return self.LOOKS.get(self.category, self.LOOKS["other"])[0]

    @property
    def tone(self):
        return self.LOOKS.get(self.category, self.LOOKS["other"])[1]

    @property
    def is_open(self):
        return self.status in ("open", "in_progress")

    @property
    def is_overdue(self):
        from django.utils import timezone

        return self.is_open and self.due_on is not None and self.due_on < timezone.localdate()


class GrievanceMessage(UUIDModel):
    grievance = models.ForeignKey(Grievance, on_delete=models.CASCADE, related_name="messages")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    body = models.TextField()
    internal = models.BooleanField(default=False, help_text="Only the committee and the Dean see internal notes.")

    class Meta:
        ordering = ["created_at"]

    @property
    def from_person(self):
        """Written by the person who raised it (no author means they had no account, or stayed anonymous)."""
        return self.author_id is None or self.author_id == self.grievance.submitted_by_id


class EthicsApplication(UUIDModel):
    STATUSES = [("submitted", "Submitted"), ("in_review", "In review"), ("returned", "Sent back"), ("approved", "Cleared"), ("rejected", "Not cleared")]
    ref_no = models.CharField(max_length=20, unique=True)
    applicant = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="ethics_applications")
    supervisor = models.ForeignKey("people.Faculty", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    title = models.CharField(max_length=250)
    summary = models.TextField()
    involves_human_participants = models.BooleanField(default=True)
    data_collection = models.TextField(blank=True, help_text="How data will be collected and stored.")
    documents = models.ManyToManyField(StoredFile, blank=True, related_name="+")
    status = models.CharField(max_length=10, choices=STATUSES, default="submitted")
    decision_note = models.TextField(blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.ref_no} {self.title}"

    @property
    def is_open(self):
        return self.status in ("submitted", "in_review", "returned")

    @property
    def tone(self):
        return {"approved": "neem", "rejected": "alert", "returned": "marigold", "in_review": "lilac"}.get(self.status, "sky")
