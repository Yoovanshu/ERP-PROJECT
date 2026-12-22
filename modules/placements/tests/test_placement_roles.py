"""Placements: office staff enter figures, a different person (office staff or the Dean) publishes them, both are audited, and the
super admin opens none of it."""
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core.models import AuditEvent
from modules.placements import services
from modules.placements.models import PlacementSeason


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dara")


@pytest.fixture
def second_clerk(make_user):
    return make_user("clerk2@test.example", "office_staff", first_name="Divya")


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin", first_name="Asha")


@pytest.fixture
def draft(structure, office):
    season = PlacementSeason(programme=structure["programme"], label="2025-26", eligible=40, placed=38, median_ctc=Decimal("12.5"),
                             average_ctc=Decimal("13.0"), highest_ctc=Decimal("20.0"))
    return services.save_season(season, office, "Consulting 50\nAnalytics 50", "Acme Analytics")


def test_the_drafter_is_recorded_and_audited_with_the_figures(draft, office):
    assert draft.drafted_by == office and not draft.published
    event = AuditEvent.objects.get(object_type="placements.PlacementSeason", object_id=str(draft.pk), action="create")
    assert event.actor == office and event.changes["after"]["drafted_by"] == office.full_name and event.changes["after"]["placed"] == "38"


def test_the_drafter_cannot_publish_their_own_figures(draft, office):
    with pytest.raises(services.PlacementProblem):  # a refusal is also a PlacementProblem, so a form can show it
        services.publish(draft, office)
    with pytest.raises(PermissionDenied):
        services.publish(draft, office)
    draft.refresh_from_db()
    assert not draft.published and draft.approved_by is None


def test_another_office_member_or_the_dean_publishes_and_the_audit_names_both(draft, office, second_clerk, dean):
    services.publish(draft, second_clerk)
    draft.refresh_from_db()
    assert draft.published and draft.approved_by == second_clerk and draft.drafted_by == office
    event = AuditEvent.objects.get(object_type="placements.PlacementSeason", object_id=str(draft.pk), action="approve")
    assert event.actor == second_clerk
    assert event.changes["before"]["drafted_by"] == office.full_name and event.changes["after"]["published_by"] == second_clerk.full_name
    services.unpublish(draft, dean)
    services.save_season(draft, second_clerk, "Consulting 100", "")  # the second clerk now changed the figures...
    with pytest.raises(PermissionDenied):
        services.publish(draft, second_clerk)  # ...so they cannot publish them
    services.publish(draft, dean)
    assert PlacementSeason.objects.get(pk=draft.pk).approved_by == dean


def test_changing_the_figures_makes_the_changer_the_drafter(draft, office, second_clerk):
    services.publish(draft, second_clerk)
    draft.placed = 37
    services.save_season(draft, second_clerk, "Consulting 100", "")
    draft.refresh_from_db()
    assert not draft.published and draft.drafted_by == second_clerk
    event = AuditEvent.objects.filter(object_type="placements.PlacementSeason", action="update", summary__contains="drafted").latest("at")
    assert event.changes["before"]["placed"] == "38" and event.changes["after"]["placed"] == "37"


def test_only_office_staff_draft_and_only_office_staff_or_the_dean_publish(draft, dean, admin, faculty, structure):
    fresh = PlacementSeason(programme=structure["programme"], label="2026-27", eligible=10, placed=5)
    for person in (dean, admin, faculty.user):
        with pytest.raises(PermissionDenied):
            services.save_season(fresh, person, "", "")
    for person in (admin, faculty.user):
        with pytest.raises(PermissionDenied):
            services.publish(draft, person)
        with pytest.raises(PermissionDenied):
            services.unpublish(draft, person)


def test_the_pages_follow_the_same_rules(draft, office, second_clerk, dean, admin, client):
    url = reverse("placements:season", args=[draft.pk])
    client.force_login(office)
    told = client.post(url, {"action": "publish"}, follow=True).content.decode()  # the drafter is told to ask someone else
    assert "someone else publishes" in told
    draft.refresh_from_db()
    assert not draft.published
    client.force_login(dean)
    assert client.get(url).status_code == 200 and client.get(reverse("placements:new")).status_code == 403  # the Dean reads and publishes, not drafts
    assert client.post(url, {"programme": str(draft.programme_id), "label": "2025-26", "eligible": 1, "placed": 1}).status_code == 403
    client.post(url, {"action": "publish"})
    draft.refresh_from_db()
    assert draft.published and draft.approved_by == dean
    client.force_login(admin)
    for page in (reverse("placements:office"), url, reverse("placements:new")):
        assert client.get(page).status_code == 403, page
    assert client.post(url, {"action": "unpublish"}).status_code == 403
    draft.refresh_from_db()
    assert draft.published
