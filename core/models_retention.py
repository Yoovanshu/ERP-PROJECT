"""The record of a retention review. It lives in its own file to keep core/models.py short; core/models.py imports it, so Django finds it.

A review never anonymises or changes anything. It lists, per retention rule, how many records are past their period and for which
people (account ids only, never names), so the data protection officer can decide what to do. Rows are never deleted.
"""
from django.conf import settings
from django.db import models

from .models import UUIDModel


class RetentionReview(UUIDModel):
    """One dated list of the records that are past their retention period (core/retention.py, the job `retention_review`).

    `results` is {rule key: {"title", "records", "people" (account ids), "by_model" ({"app.Model": count})}} for every rule that has
    something due. `schedule` is the schedule that was in force (rule key to its plain period), so an old review can be read as it was.
    `decided_by`, `decided_at` and `decision_note` are for the data protection officer's decision, written when the officer has looked.
    """

    reviewed_on = models.DateField(db_index=True)
    results = models.JSONField(default=dict, blank=True)
    schedule = models.JSONField(default=dict, blank=True)
    total_records = models.PositiveIntegerField(default=0)
    total_people = models.PositiveIntegerField(default=0)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-reviewed_on", "-created_at"]

    def __str__(self):
        return f"Retention review of {self.reviewed_on:%d %b %Y}: {self.total_records} records, {self.total_people} people"
