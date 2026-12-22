"""Doctoral lifecycle: scholars, supervisors and milestones.

Public milestones (viva voce, pre-submission seminars, progress report
schedules) appear on the public PhD page automatically instead of as one-off PDFs.
"""
from django.conf import settings
from django.db import models

from core.approvals import ApprovableMixin
from core.models import StoredFile, UUIDModel


class PhDScholar(UUIDModel):
    FELLOWSHIPS = [("jrf", "JRF"), ("non_net", "Non-NET fellowship"), ("other", "Other fellowship"), ("none", "No fellowship")]
    STAGES = [("coursework", "Coursework"), ("research", "Research"), ("submitted", "Thesis submitted"), ("awarded", "Degree awarded")]
    student = models.OneToOneField("people.Student", on_delete=models.CASCADE, related_name="phd")
    registration_date = models.DateField(null=True, blank=True)
    research_area = models.CharField(max_length=160, blank=True)
    tentative_title = models.CharField(max_length=300, blank=True)
    fellowship = models.CharField(max_length=10, choices=FELLOWSHIPS, default="none")
    coursework_phase = models.CharField(max_length=80, blank=True, help_text='e.g. "Phase 1 (2025-26)".')
    stage = models.CharField(max_length=12, choices=STAGES, default="coursework")
    is_demo = models.BooleanField(default=False, help_text="Fictional demo scholar. Public pages say so.")

    class Meta:
        ordering = ["student__full_name"]

    def __str__(self):
        return str(self.student)

    @property
    def colour(self):
        return "lilac"


class Supervision(UUIDModel):
    ROLES = [("supervisor", "Supervisor"), ("co_supervisor", "Co-supervisor")]
    scholar = models.ForeignKey(PhDScholar, on_delete=models.CASCADE, related_name="supervisions")
    faculty = models.ForeignKey("people.Faculty", null=True, blank=True, on_delete=models.SET_NULL, related_name="supervisions")
    external_name = models.CharField(max_length=120, blank=True, help_text="Supervisor from a college, if not department faculty.")
    external_institution = models.CharField(max_length=160, blank=True)
    role = models.CharField(max_length=15, choices=ROLES, default="supervisor")

    def __str__(self):
        who = self.faculty.display_name if self.faculty_id else self.external_name
        return f"{who} ({self.get_role_display()})"


class Milestone(UUIDModel):
    KINDS = [
        ("coursework", "Coursework"),
        ("proposal", "Research proposal"),
        ("drc", "DRC meeting"),
        ("rac", "RAC meeting"),
        ("progress_report", "Six-monthly progress report"),
        ("pre_submission", "Pre-submission seminar"),
        ("thesis_submission", "Thesis submission"),
        ("viva", "Viva voce"),
    ]
    STATUSES = [("upcoming", "Upcoming"), ("scheduled", "Scheduled"), ("submitted", "Submitted"), ("completed", "Completed"), ("waived", "Waived")]
    scholar = models.ForeignKey(PhDScholar, on_delete=models.CASCADE, related_name="milestones")
    kind = models.CharField(max_length=20, choices=KINDS)
    title = models.CharField(max_length=200, blank=True)
    due_on = models.DateField(null=True, blank=True)
    scheduled_at = models.DateTimeField(null=True, blank=True)
    venue_name = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default="upcoming")
    document = models.ForeignKey(StoredFile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    supervisor_signed_off = models.BooleanField(default=False)
    is_public = models.BooleanField(default=False, help_text="List on the public PhD page (vivas and seminars are public).")
    notes = models.TextField(blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    signed_off_at = models.DateTimeField(null=True, blank=True)
    reminded_at = models.DateTimeField(null=True, blank=True, help_text="When the scholar was reminded it is due.")

    PUBLIC_KINDS = ("pre_submission",)  # held in public; the schedule appears on the website when it is scheduled
    PUBLIC_AFTER_AWARD = ("viva",)  # a viva becomes public only after the Dean has approved the award
    ICONS = {"coursework": "book-open", "proposal": "lightbulb", "drc": "users", "rac": "users-round", "progress_report": "file-text",
             "pre_submission": "presentation", "thesis_submission": "book-marked", "viva": "mic"}

    class Meta:
        ordering = ["due_on", "scheduled_at"]

    def __str__(self):
        return f"{self.get_kind_display()} for {self.scholar}"

    @property
    def label(self):
        return self.title or self.get_kind_display()

    @property
    def icon(self):
        return self.ICONS.get(self.kind, "circle-dot")

    @property
    def when(self):
        """The date that matters: when it is held, or when it is due."""
        from django.utils import timezone

        return timezone.localtime(self.scheduled_at).date() if self.scheduled_at else self.due_on

    @property
    def is_done(self):
        return self.status in ("completed", "waived")

    @property
    def is_overdue(self):
        from django.utils import timezone

        return self.status == "upcoming" and self.due_on is not None and self.due_on < timezone.localdate()

    @property
    def needs_sign_off(self):
        return self.status == "submitted" and not self.supervisor_signed_off


class PhDAward(ApprovableMixin, UUIDModel):
    """The award of a degree, in two steps by two people: the PhD coordinator records that the viva was held, and the Dean approves.

    The scholar's stage becomes "awarded" only when the Dean approves (the chain "phd-award", one step, role dean). The coordinator who
    recorded it, the scholar and the scholar's supervisors can never approve it (see `approval_parties`). Rows are never deleted.
    """

    STATUSES = [("pending", "Waiting for the Dean"), ("approved", "Approved"), ("rejected", "Not approved"), ("returned", "Sent back")]
    scholar = models.ForeignKey(PhDScholar, on_delete=models.PROTECT, related_name="awards")
    milestone = models.ForeignKey(Milestone, on_delete=models.PROTECT, related_name="awards")
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    outcome = models.TextField(blank=True, help_text="What the examiners recommended, as the coordinator recorded it.")
    status = models.CharField(max_length=10, choices=STATUSES, default="pending")
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Award for {self.scholar} ({self.get_status_display()})"

    def approval_parties(self):
        """Never the coordinator who recorded the viva, the scholar, or anyone who supervises the scholar."""
        found = {self.recorded_by_id}
        if self.scholar.student.user_id:
            found.add(self.scholar.student.user_id)
        found |= {s.faculty.user_id for s in self.scholar.supervisions.select_related("faculty") if s.faculty_id and s.faculty.user_id}
        return found

    def on_final_approval(self, actor):
        from . import awards

        awards.approved(self, actor)

    def on_rejected(self, actor, comment):
        from . import awards

        awards.closed(self, "rejected", actor, comment)

    def on_returned(self, actor, comment):
        from . import awards

        awards.closed(self, "returned", actor, comment)
