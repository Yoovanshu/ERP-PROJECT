import pytest

from modules.spaces import services
from modules.spaces.models import VenueOccupancy


@pytest.mark.django_db
def test_reserve_blocks_overlap(venue, aware):
    services.reserve(venue, aware(1, "10:00"), aware(1, "11:00"), "booking", "a", "Talk")
    with pytest.raises(services.HallTaken):
        services.reserve(venue, aware(1, "10:30"), aware(1, "11:30"), "booking", "b", "Other")


@pytest.mark.django_db
def test_touching_slots_are_fine_and_release_frees(venue, aware):
    services.reserve(venue, aware(1, "10:00"), aware(1, "11:00"), "booking", "a", "Talk")
    services.reserve(venue, aware(1, "11:00"), aware(1, "12:00"), "booking", "b", "Next")
    assert services.release("booking", "a") == 1
    services.reserve(venue, aware(1, "10:15"), aware(1, "10:45"), "booking", "c", "Short")
    assert VenueOccupancy.objects.filter(status="released").count() == 1


@pytest.mark.django_db
def test_free_venues_respects_capacity(venue, aware):
    assert venue in services.free_venues(aware(2, "09:00"), aware(2, "10:00"), min_capacity=50)
    assert venue not in services.free_venues(aware(2, "09:00"), aware(2, "10:00"), min_capacity=500)
