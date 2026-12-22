"""Internal assessment: components per offering, marks per student, a release per group, and a lock.

Students see a component's marks once the instructor of their group releases it, and every mark once the programme
coordinator locks the offering (locked marks can no longer change). A lock that is lifted keeps its row, so who locked and
who unlocked, and when, stays in the table.
"""
from django.conf import settings
from django.db import models

from core.models import UUIDModel


class AssessmentComponent(UUIDModel):
    offering = models.ForeignKey("academics.CourseOffering", on_delete=models.CASCADE, related_name="components")
    name = models.CharField(max_length=80, help_text='e.g. "Mid-term test".')
    max_marks = models.DecimalField(max_digits=5, decimal_places=1)
    weight = models.DecimalField(max_digits=5, decimal_places=1, help_text="Share of the internal total, in percent.")
    order = models.PositiveSmallIntegerField(default=0)
    released_at = models.DateTimeField(null=True, blank=True, help_text="When students could first see these marks (the first group release).")

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return f"{self.offering.course.code} {self.name}"


class Mark(UUIDModel):
    component = models.ForeignKey(AssessmentComponent, on_delete=models.CASCADE, related_name="marks")
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="marks")
    marks = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    absent = models.BooleanField(default=False)
    entered_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                   help_text="The latest person to change this mark. The audit log keeps every change.")

    class Meta:
        unique_together = [("component", "student")]

    def __str__(self):
        return f"{self.student} {self.component}: {self.marks}"


class ComponentRelease(UUIDModel):
    """One component released to the students of one teaching group, by the instructor of that group (or by the lock)."""

    component = models.ForeignKey(AssessmentComponent, on_delete=models.CASCADE, related_name="releases")
    group = models.ForeignKey("academics.TeachingGroup", on_delete=models.CASCADE, related_name="+")
    released_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        unique_together = [("component", "group")]

    def __str__(self):
        return f"{self.component} released to {self.group}"


class MarkLock(UUIDModel):
    """A lock on an offering's marks. A lock that is lifted keeps its row (`unlocked_at`, `unlocked_by`); a new lock is a new row."""

    offering = models.ForeignKey("academics.CourseOffering", on_delete=models.CASCADE, related_name="mark_locks")
    locked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField(max_length=200, blank=True)
    unlocked_at = models.DateTimeField(null=True, blank=True)
    unlocked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    unlock_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["offering"], condition=models.Q(unlocked_at__isnull=True), name="one_active_mark_lock")]

    def __str__(self):
        return f"Marks {'locked' if self.unlocked_at is None else 'were locked'} for {self.offering}"
