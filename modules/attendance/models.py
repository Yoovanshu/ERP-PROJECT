"""Attendance against dated class sessions, plus duty and medical leave."""
from django.conf import settings
from django.db import models

from core.approvals import ApprovableMixin
from core.models import StoredFile, UUIDModel


class AttendancePolicy(UUIDModel):
    """Minimum attendance and edit window. A row without a programme is the default."""

    programme = models.OneToOneField("academics.Programme", null=True, blank=True, on_delete=models.CASCADE, related_name="attendance_policy")
    min_percent = models.PositiveSmallIntegerField(default=75)
    edit_window_hours = models.PositiveSmallIntegerField(default=72, help_text="How long faculty can change a register themselves.")
    reopen_hours = models.PositiveSmallIntegerField(default=48, help_text="How long a register stays open for its teacher after the programme coordinator reopens it.")

    class Meta:
        verbose_name_plural = "attendance policies"

    def __str__(self):
        return f"{self.programme or 'Default'}: {self.min_percent}%"


class AttendanceRecord(UUIDModel):
    STATUSES = [
        ("present", "Present"),
        ("absent", "Absent"),
        ("late", "Late"),
        ("on_duty", "On duty"),
        ("medical", "Medical leave"),
    ]
    COUNTS_AS_PRESENT = {"present", "late", "on_duty", "medical"}
    METHODS = [("manual", "Marked by faculty"), ("qr", "Scanned code"), ("leave", "Approved leave")]
    session = models.ForeignKey("timetable.ClassSession", on_delete=models.CASCADE, related_name="attendance")
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="attendance")
    status = models.CharField(max_length=10, choices=STATUSES, default="present")
    method = models.CharField(max_length=10, choices=METHODS, default="manual")
    marked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    marked_at = models.DateTimeField(auto_now=True)
    note = models.CharField(max_length=160, blank=True)

    class Meta:
        unique_together = [("session", "student")]
        indexes = [models.Index(fields=["student", "status"])]

    def __str__(self):
        return f"{self.student} {self.get_status_display()} in {self.session}"


class RegisterReopen(UUIDModel):
    """The programme coordinator reopened one register for its teacher, for a limited time, with a reason. The row is kept as history."""

    session = models.ForeignKey("timetable.ClassSession", on_delete=models.CASCADE, related_name="reopenings")
    reopened_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    reason = models.CharField(max_length=200)
    expires_at = models.DateTimeField(help_text="The teacher can change the register until this moment.")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Register reopened for {self.session} until {self.expires_at:%d %b %H:%M}"


class LeaveRequest(ApprovableMixin, UUIDModel):
    KINDS = [("on_duty", "On duty (event or official work)"), ("medical", "Medical leave")]
    STATUSES = [("pending", "Waiting for approval"), ("returned", "Sent back"), ("approved", "Approved"), ("rejected", "Not approved"), ("cancelled", "Cancelled")]
    ref_no = models.CharField(max_length=20, unique=True)
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="leave_requests")
    kind = models.CharField(max_length=10, choices=KINDS)
    from_date = models.DateField()
    to_date = models.DateField()
    reason = models.TextField()
    evidence = models.ForeignKey(StoredFile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    booking_ref = models.CharField(max_length=20, blank=True, help_text="Hall booking this duty leave belongs to, if any.")
    status = models.CharField(max_length=10, choices=STATUSES, default="pending")
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "created_at"])]  # the waiting list, and the counter in the sidebar

    def __str__(self):
        return f"{self.ref_no} {self.student} {self.get_kind_display()}"

    def approval_scope(self):
        return {"programme": self.student.programme_id}

    def on_final_approval(self, actor):
        from . import services

        services.apply_leave(self, actor)

    def on_rejected(self, actor, comment):
        from . import services

        services.close_leave(self, "rejected", actor, comment)

    def on_returned(self, actor, comment):
        from . import services

        services.close_leave(self, "returned", actor, comment)


class AttendanceCode(UUIDModel):
    """A short-lived code shown on the projector; students enter or scan it to mark themselves."""

    session = models.ForeignKey("timetable.ClassSession", on_delete=models.CASCADE, related_name="attendance_codes")
    code = models.CharField(max_length=8)
    expires_at = models.DateTimeField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-expires_at"]
