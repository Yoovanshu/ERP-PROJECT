"""Placement figures per programme and season. Aggregates only: never individual offers."""
from django.conf import settings
from django.db import models

from core.models import UUIDModel


class PlacementSeason(UUIDModel):
    programme = models.ForeignKey("academics.Programme", on_delete=models.CASCADE, related_name="placement_seasons")
    label = models.CharField(max_length=20, help_text='Season, e.g. "2024-25".')
    eligible = models.PositiveSmallIntegerField(default=0)
    placed = models.PositiveSmallIntegerField(default=0)
    median_ctc = models.DecimalField("Median CTC (lakh per annum)", max_digits=6, decimal_places=2, null=True, blank=True)
    average_ctc = models.DecimalField("Average CTC (lakh per annum)", max_digits=6, decimal_places=2, null=True, blank=True)
    highest_ctc = models.DecimalField("Highest CTC (lakh per annum)", max_digits=6, decimal_places=2, null=True, blank=True)
    sectors = models.JSONField(default=list, blank=True, help_text='[{"name": "Consulting", "share": 24}] with shares in percent.')
    notes = models.CharField(max_length=255, blank=True)
    drafted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                   help_text="Whoever last entered or changed the figures. A different person publishes them.")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                    help_text="Whoever published the figures.")
    published = models.BooleanField(default=False)
    is_demo = models.BooleanField(default=False, help_text="Illustrative figures, not the department's real data.")

    class Meta:
        ordering = ["-label", "programme__order"]
        unique_together = [("programme", "label")]

    def __str__(self):
        return f"{self.programme.short_name} {self.label}"

    @property
    def placed_percent(self):
        return round(self.placed * 100 / self.eligible) if self.eligible else 0


class Recruiter(UUIDModel):
    name = models.CharField(max_length=120, unique=True)
    sector = models.CharField(max_length=80, blank=True)
    url = models.URLField(blank=True)
    seasons = models.ManyToManyField(PlacementSeason, blank=True, related_name="recruiters")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name
