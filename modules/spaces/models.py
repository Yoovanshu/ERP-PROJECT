"""Halls and rooms, and the single occupancy table that makes double booking impossible.

Every use of a hall (a class session, an approved booking, an exam, maintenance)
writes one VenueOccupancy row. On PostgreSQL an exclusion constraint (migration
0002) refuses two held/confirmed rows for the same hall that overlap in time,
whatever the application code does. services.reserve() also checks first, so
people get a friendly message instead of a database error.
"""
from django.db import models
from django.db.models import F, Q
from django.utils.text import slugify

from core.models import UUIDModel

FACILITIES = [
    ("projector", "Projector"),
    ("ac", "Air conditioning"),
    ("mic", "Microphone"),
    ("recording", "Lecture recording"),
    ("computers", "Computers"),
    ("whiteboard", "Whiteboard"),
    ("video_conf", "Video conferencing"),
    ("stage", "Stage"),
]


class Building(UUIDModel):
    name = models.CharField(max_length=120)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name


class Venue(UUIDModel):
    KINDS = [
        ("lecture_hall", "Lecture hall"),
        ("seminar_room", "Seminar room"),
        ("lab", "Computer lab"),
        ("conference", "Conference room"),
        ("auditorium", "Auditorium"),
    ]
    building = models.ForeignKey(Building, null=True, blank=True, on_delete=models.SET_NULL, related_name="venues")
    name = models.CharField(max_length=80)
    slug = models.SlugField(unique=True, max_length=90)
    kind = models.CharField(max_length=20, choices=KINDS, default="lecture_hall")
    capacity = models.PositiveSmallIntegerField(default=60)
    floor = models.CharField(max_length=30, blank=True)
    facilities = models.JSONField(default=list, blank=True, help_text="Keys from spaces.models.FACILITIES.")
    bookable_by = models.JSONField(default=list, blank=True, help_text='Role keys allowed to request this hall, e.g. ["faculty", "office_bearer"]. Empty means office only.')
    min_notice_hours = models.PositiveSmallIntegerField(default=24)
    max_duration_hours = models.PositiveSmallIntegerField(default=4)
    buffer_minutes = models.PositiveSmallIntegerField(default=15, help_text="Kept free before and after bookings for setting up.")
    notes = models.CharField(max_length=255, blank=True)
    order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    is_demo = models.BooleanField(default=False, help_text="Placeholder hall until the real list arrives.")

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)[:90]
        super().save(*args, **kwargs)

    def facility_labels(self):
        names = dict(FACILITIES)
        return [names.get(key, key) for key in self.facilities]


class VenueOccupancy(UUIDModel):
    SOURCES = [
        ("class_session", "Class"),
        ("booking", "Booking"),
        ("exam", "Examination"),
        ("maintenance", "Maintenance"),
    ]
    STATUSES = [("held", "Held"), ("confirmed", "Confirmed"), ("released", "Released")]
    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="occupancies")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    source_type = models.CharField(max_length=20, choices=SOURCES)
    source_id = models.CharField(max_length=64, blank=True)
    title = models.CharField(max_length=160, help_text="What people see on the live board.")
    detail = models.CharField(max_length=160, blank=True, help_text="Second line on the board, e.g. faculty name.")
    tone = models.CharField(max_length=20, blank=True, help_text="Programme colour for boards and calendars.")
    status = models.CharField(max_length=10, choices=STATUSES, default="confirmed")

    class Meta:
        ordering = ["starts_at"]
        verbose_name_plural = "venue occupancies"
        indexes = [
            models.Index(fields=["venue", "starts_at"]),
            models.Index(fields=["source_type", "source_id"]),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(ends_at__gt=F("starts_at")), name="spaces_occupancy_ends_after_start"),
        ]

    def __str__(self):
        return f"{self.venue}: {self.title} ({self.starts_at:%d %b %H:%M})"


class Blackout(UUIDModel):
    """Periods when a hall (or every hall) cannot be booked, e.g. exam weeks."""

    venue = models.ForeignKey(Venue, null=True, blank=True, on_delete=models.CASCADE, related_name="blackouts",
                              help_text="Leave empty to block every hall.")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    reason = models.CharField(max_length=160)
    applies_to = models.JSONField(default=list, blank=True, help_text='Kinds blocked, e.g. ["booking"]. Empty blocks everything except classes.')

    class Meta:
        ordering = ["starts_at"]

    def __str__(self):
        return self.reason
