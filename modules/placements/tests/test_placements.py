"""Placement rules: reading sectors and recruiters, checks before publishing, drafts on change,
and the public page showing published seasons only."""
from decimal import Decimal

import pytest
from django.urls import reverse

from modules.placements import services
from modules.placements.models import PlacementSeason


def test_sectors_are_read_from_plain_lines():
    assert services.parse_sectors("Consulting 24\nAnalytics: 30%\n\nOthers - 6") == [
        {"name": "Consulting", "share": 24.0}, {"name": "Analytics", "share": 30.0}, {"name": "Others", "share": 6.0}]
    with pytest.raises(services.PlacementProblem):
        services.parse_sectors("Consulting sixty")
    with pytest.raises(services.PlacementProblem):
        services.parse_sectors("A 70\nB 40")
    assert services.parse_recruiters("Acme: Analytics, Beta\nGamma") == [("Acme", "Analytics"), ("Beta", ""), ("Gamma", "")]


def test_publish_checks_and_drafts(structure, office, make_user):
    publisher = make_user("publisher@test.example", "office_staff", first_name="Divya")
    season = PlacementSeason(programme=structure["programme"], label="2025-26", eligible=40, placed=45)
    with pytest.raises(services.PlacementProblem):
        services.save_season(season, office, "Consulting 50")
    season.placed = 38
    season.median_ctc, season.average_ctc, season.highest_ctc = Decimal("12.5"), Decimal("13.0"), Decimal("20.0")
    services.save_season(season, office, "Consulting 50\nAnalytics 50", "Acme Analytics: Analytics\nBeta Bank")
    assert season.recruiters.count() == 2 and not season.published
    services.publish(season, publisher)  # a different person from the one who entered the figures
    assert season.published and season.approved_by == publisher and season.drafted_by == office
    season.placed = 39
    services.save_season(season, office, "Consulting 100", "")
    assert not PlacementSeason.objects.get(pk=season.pk).published  # changed figures go back to draft


def test_public_page_shows_published_seasons_only(client, structure, office):
    draft = PlacementSeason.objects.create(programme=structure["programme"], label="2024-25", eligible=40, placed=30, median_ctc=Decimal("9.9"))  # no drafter on record
    page = client.get(reverse("placements:public")).content.decode()
    assert "Figures coming soon" in page
    services.publish(draft, office)
    page = client.get(reverse("placements:public")).content.decode()
    assert "2024-25" in page and "75" in page
