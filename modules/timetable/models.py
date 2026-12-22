"""Periods, timetable versions and the dated class sessions they generate.

A TimetableVersion is a weekly pattern (TimetableEntry rows). Publishing it
creates one ClassSession per date in the term (skipping holidays) and reserves
the hall for each through spaces. After that, faculty move or cancel single
sessions without touching the weekly pattern.
"""
from django.conf import settings
from django.db import models

from core.models import UUIDModel

WEEKDAYS = [(1, "Monday"), (2, "Tuesday"), (3, "Wednesday"), (4, "Thursday"), (5, "Friday"), (6, "Saturday")]


class Period(UUIDModel):
    label = models.CharField(max_length=20, help_text='e.g. "P1".')
    starts_at = models.TimeField()
    ends_at = models.TimeField()
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "starts_at"]

    def __str__(self):
        return f"{self.label} {self.starts_at:%H:%M}-{self.ends_at:%H:%M}"


class TimetableVersion(UUIDModel):
    STATUSES = [("draft", "Draft"), ("published", "Published"), ("superseded", "Superseded")]
    term = models.ForeignKey("academics.Term", on_delete=models.PROTECT, related_name="timetable_versions")
    label = models.CharField(max_length=120, help_text='e.g. "Revised, August 2026".')
    status = models.CharField(max_length=12, choices=STATUSES, default="draft")
    effective_from = models.DateField()
    notes = models.TextField(blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    programme = models.ForeignKey("academics.Programme", null=True, blank=True, on_delete=models.PROTECT, related_name="timetable_versions",
                                  help_text="A draft for one programme, built by its coordinator. Empty for the whole department (office staff only).")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-effective_from", "-created_at"]

    def __str__(self):
        return f"{self.label} ({self.get_status_display()})"


class TimetableEntry(UUIDModel):
    version = models.ForeignKey(TimetableVersion, on_delete=models.CASCADE, related_name="entries")
    weekday = models.PositiveSmallIntegerField(choices=WEEKDAYS)
    period = models.ForeignKey(Period, on_delete=models.PROTECT, related_name="entries")
    group = models.ForeignKey("academics.TeachingGroup", on_delete=models.CASCADE, related_name="timetable_entries")
    venue = models.ForeignKey("spaces.Venue", null=True, blank=True, on_delete=models.SET_NULL, related_name="timetable_entries")
    faculty = models.ManyToManyField("people.Faculty", blank=True, related_name="timetable_entries")
    note = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["weekday", "period__order"]
        unique_together = [("version", "weekday", "period", "group")]
        verbose_name_plural = "timetable entries"

    def __str__(self):
        return f"{self.get_weekday_display()} {self.period.label}: {self.group}"


class ClassSession(UUIDModel):
    """One dated class. Attendance is marked against sessions."""

    STATUSES = [
        ("scheduled", "Scheduled"),
        ("conducted", "Conducted"),
        ("cancelled", "Cancelled"),
        ("rescheduled", "Moved"),
        ("extra", "Extra class"),
    ]
    group = models.ForeignKey("academics.TeachingGroup", on_delete=models.CASCADE, related_name="sessions")
    date = models.DateField(db_index=True)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    venue = models.ForeignKey("spaces.Venue", null=True, blank=True, on_delete=models.SET_NULL, related_name="sessions")
    faculty = models.ManyToManyField("people.Faculty", blank=True, related_name="sessions")
    status = models.CharField(max_length=12, choices=STATUSES, default="scheduled")
    origin_entry = models.ForeignKey(TimetableEntry, null=True, blank=True, on_delete=models.SET_NULL, related_name="sessions")
    rescheduled_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="moved_to")
    topic = models.CharField(max_length=200, blank=True, help_text="What was covered (faculty log).")
    note = models.CharField(max_length=200, blank=True, help_text="Shown to students, e.g. why a class was moved.")

    class Meta:
        ordering = ["starts_at"]
        indexes = [models.Index(fields=["group", "date"]), models.Index(fields=["status", "ends_at"])]  # the second: classes that ended with no register

    def __str__(self):
        return f"{self.group} on {self.date:%d %b}"

    @property
    def is_active(self):
        return self.status in {"scheduled", "conducted", "extra"}
