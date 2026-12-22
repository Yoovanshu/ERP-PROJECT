"""Halls: office staff add and change halls and blackouts; the Dean reads them; the super admin opens none of it."""
import datetime

import pytest
from django.urls import reverse
from django.utils import timezone

from modules.spaces.models import Blackout


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dara")


@pytest.fixture
def blackout(venue):
    now = timezone.now()
    return Blackout.objects.create(venue=venue, starts_at=now + datetime.timedelta(days=1), ends_at=now + datetime.timedelta(days=2), reason="Exam week")


def test_office_staff_add_and_change_halls_and_blackouts(office, venue, blackout, client):
    client.force_login(office)
    assert client.get(reverse("spaces:hall_new")).status_code == 200
    assert client.get(reverse("spaces:hall_edit", args=[venue.pk])).status_code == 200
    assert "Add a blackout" in client.get(reverse("spaces:halls")).content.decode()
    assert client.post(reverse("spaces:blackout_end", args=[blackout.pk])).status_code == 302


def test_the_dean_reads_the_halls_but_changes_nothing(dean, venue, blackout, client):
    client.force_login(dean)
    page = client.get(reverse("spaces:halls"))
    assert page.status_code == 200 and "Add a blackout" not in page.content.decode() and "Add a hall" not in page.content.decode()
    assert client.get(reverse("spaces:hall_new")).status_code == 403
    assert client.get(reverse("spaces:hall_edit", args=[venue.pk])).status_code == 403
    assert client.post(reverse("spaces:halls"), {"reason": "Holiday", "starts_at": "2026-10-20 09:00", "ends_at": "2026-10-20 18:00"}).status_code == 403
    assert client.post(reverse("spaces:blackout_end", args=[blackout.pk])).status_code == 403
    assert Blackout.objects.count() == 1


def test_the_public_pages_need_no_sign_in(client, venue):
    for name in ("spaces:campus", "spaces:board", "spaces:public_halls"):
        assert client.get(reverse(name)).status_code == 200
