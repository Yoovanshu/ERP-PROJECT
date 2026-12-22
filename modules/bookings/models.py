"""Student bodies and hall requests.

A request holds its hall slot while it waits for approval (VenueOccupancy with
status "held"), so two bodies can never both be approved for the same slot.
Holds lapse after BOOKING_HOLD_HOURS if nobody decides.
"""
from django.conf import settings
from django.db import models
from django.utils.text import slugify

from core.approvals import ApprovableMixin
from core.models import StoredFile, UUIDModel


class StudentBody(UUIDModel):
    KINDS = [
        ("council", "Council"),
        ("committee", "Committee"),
        ("cell", "Cell"),
        ("club", "Club"),
        ("placement_team", "Placement team"),
        ("society", "Society"),
    ]
    TONES = [("sky", "Sky"), ("bougainvillea", "Bougainvillea"), ("marigold", "Marigold"), ("neem", "Neem"), ("lilac", "Lilac")]
    name = models.CharField(max_length=120)
    slug = models.SlugField(unique=True, max_length=130)
    kind = models.CharField(max_length=20, choices=KINDS, default="committee")
    programmes = models.ManyToManyField("academics.Programme", blank=True, related_name="student_bodies")
    faculty_advisor = models.ForeignKey("people.Faculty", null=True, blank=True, on_delete=models.SET_NULL, related_name="advised_bodies")
    description = models.TextField(blank=True)
    email = models.EmailField(blank=True)
    website = models.URLField(blank=True)
    tone = models.CharField(max_length=20, choices=TONES, default="sky")
    is_public = models.BooleanField(default=True)
    is_demo = models.BooleanField(default=False)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "student bodies"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)[:130]
        super().save(*args, **kwargs)

    @property
    def colour(self):
        return self.tone


class BodyMembership(UUIDModel):
    POSITIONS = [
        ("convenor", "Convenor"),
        ("co_convenor", "Co-convenor"),
        ("president", "President"),
        ("secretary", "Secretary"),
        ("head", "Head"),
        ("coordinator", "Coordinator"),
        ("member", "Member"),
    ]
    OFFICE_BEARER_POSITIONS = {"convenor", "co_convenor", "president", "secretary", "head", "coordinator"}
    body = models.ForeignKey(StudentBody, on_delete=models.CASCADE, related_name="memberships")
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="body_memberships")
    position = models.CharField(max_length=20, choices=POSITIONS, default="member")
    since = models.DateField(null=True, blank=True)
    until = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["body", "position"]
        unique_together = [("body", "student")]

    def __str__(self):
        return f"{self.student} ({self.get_position_display()}, {self.body})"

    @property
    def is_office_bearer(self):
        return self.position in self.OFFICE_BEARER_POSITIONS


class BookingRequest(ApprovableMixin, UUIDModel):
    KINDS = [
        ("event", "Event"),
        ("meeting", "Meeting"),
        ("workshop", "Workshop"),
        ("guest_lecture", "Guest lecture"),
        ("extra_class", "Extra class"),
        ("other", "Other"),
    ]
    STATUSES = [
        ("pending", "Waiting for approval"),
        ("returned", "Sent back for changes"),
        ("approved", "Approved"),
        ("rejected", "Not approved"),
        ("cancelled", "Cancelled"),
        ("expired", "Lapsed"),
    ]
    EQUIPMENT = [("projector", "Projector"), ("mic", "Microphone"), ("laptop", "Laptop"), ("speakers", "Speakers"),
                 ("video_conf", "Video call setup"), ("recording", "Recording")]
    ref_no = models.CharField(max_length=20, unique=True)
    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="booking_requests")
    body = models.ForeignKey(StudentBody, null=True, blank=True, on_delete=models.SET_NULL, related_name="bookings")
    kind = models.CharField(max_length=20, choices=KINDS, default="event")
    title = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    expected_attendance = models.PositiveSmallIntegerField(default=30)
    venue = models.ForeignKey("spaces.Venue", on_delete=models.PROTECT, related_name="booking_requests")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    setup_minutes = models.PositiveSmallIntegerField(default=15)
    teardown_minutes = models.PositiveSmallIntegerField(default=15)
    equipment = models.JSONField(default=list, blank=True)
    external_guests = models.JSONField(default=list, blank=True, help_text='List of {"name", "organisation"}.')
    public_listing = models.BooleanField(default=False, help_text="Show on the public events page once approved.")
    status = models.CharField(max_length=12, choices=STATUSES, default="pending")
    hold_expires_at = models.DateTimeField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-starts_at"]
        indexes = [models.Index(fields=["status", "starts_at"])]

    def __str__(self):
        return f"{self.ref_no} {self.title}"

    def approval_scope(self):
        return {"student_body": self.body_id, "venue": self.venue_id}

    def on_final_approval(self, actor):
        from . import services

        services.confirm(self, actor)

    def on_rejected(self, actor, comment):
        from . import services

        services.close(self, "rejected", actor, comment)

    def on_returned(self, actor, comment):
        from . import services

        services.close(self, "returned", actor, comment)

    @property
    def colour(self):
        return self.body.tone if self.body_id else "sky"

    @property
    def is_open(self):
        return self.status in {"pending", "returned"}


class EventReport(UUIDModel):
    booking = models.OneToOneField(BookingRequest, on_delete=models.CASCADE, related_name="report")
    actual_attendance = models.PositiveSmallIntegerField(default=0)
    summary = models.TextField()
    photos = models.ManyToManyField(StoredFile, blank=True, related_name="+")
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    def __str__(self):
        return f"Report for {self.booking}"
