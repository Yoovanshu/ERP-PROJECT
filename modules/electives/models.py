"""Elective windows, student preferences and allocations.

Confirming an allocation creates enrolments and teaching group memberships, so
timetables, attendance and marks follow the student automatically.
"""
from django.db import models

from core.models import UUIDModel


class ElectiveWindow(UUIDModel):
    # The one way places are given (services.allocate). A second rule would be built in `allocate` first, then listed here.
    RULES = [("preference", "Preference order, then capacity")]
    STATUSES = [("draft", "Draft"), ("open", "Open"), ("closed", "Closed"), ("allocated", "Allocated"), ("published", "Results published")]
    term = models.ForeignKey("academics.Term", on_delete=models.PROTECT, related_name="elective_windows")
    programme = models.ForeignKey("academics.Programme", null=True, blank=True, on_delete=models.CASCADE, related_name="elective_windows",
                                  help_text="The programme that runs this window (its coordinator manages it). Empty for shared electives.")
    batches = models.ManyToManyField("academics.Batch", related_name="elective_windows", help_text="Who ranks: every active student in these batches.")
    title = models.CharField(max_length=160, help_text='e.g. "Semester III open elective".')
    basket = models.CharField(max_length=40, blank=True)
    instructions = models.TextField(blank=True)
    opens_at = models.DateTimeField()
    closes_at = models.DateTimeField()
    rule = models.CharField(max_length=12, choices=RULES, default="preference")
    min_choices = models.PositiveSmallIntegerField(default=1)
    max_choices = models.PositiveSmallIntegerField(default=3)
    picks = models.PositiveSmallIntegerField(default=1, help_text="How many electives each student finally gets.")
    status = models.CharField(max_length=10, choices=STATUSES, default="draft")

    class Meta:
        ordering = ["-opens_at"]

    def __str__(self):
        return self.title

    @property
    def colour(self):
        return self.programme.colour if self.programme_id else "lilac"

    @property
    def places_text(self):
        """How places are really given, in words, whatever an old window has saved in `rule`."""
        return self.RULES[0][1]


class ElectiveOption(UUIDModel):
    window = models.ForeignKey(ElectiveWindow, on_delete=models.CASCADE, related_name="options")
    offering = models.ForeignKey("academics.CourseOffering", on_delete=models.PROTECT, related_name="elective_options")
    group = models.ForeignKey("academics.TeachingGroup", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                              help_text="Teaching group students join when allocated.")
    capacity = models.PositiveSmallIntegerField(default=40)
    eligibility = models.JSONField(default=dict, blank=True, help_text='e.g. {"programmes": ["mba-ba"]}.')
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "offering__course__code"]

    def __str__(self):
        return str(self.offering.course)


class ElectivePreference(UUIDModel):
    window = models.ForeignKey(ElectiveWindow, on_delete=models.CASCADE, related_name="preferences")
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="elective_preferences")
    rankings = models.JSONField(default=list, help_text="Option ids, first choice first.")
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("window", "student")]

    def __str__(self):
        return f"{self.student} for {self.window}"


class ElectiveAllocation(UUIDModel):
    METHODS = [("auto", "Automatic"), ("manual", "Set by coordinator")]
    window = models.ForeignKey(ElectiveWindow, on_delete=models.CASCADE, related_name="allocations")
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="elective_allocations")
    option = models.ForeignKey(ElectiveOption, on_delete=models.CASCADE, related_name="allocations")
    method = models.CharField(max_length=6, choices=METHODS, default="auto")
    rank_given = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Which of the student's choices this was.")

    class Meta:
        unique_together = [("window", "student", "option")]

    def __str__(self):
        return f"{self.student} -> {self.option}"
