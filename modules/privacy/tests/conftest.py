"""Fixtures for the privacy tests: a published notice, officers, and a way to sign a person in past the two-step gate."""
import datetime

import pytest
from django.core.cache import cache
from django.utils import timezone

from core.tests.matrix_world import sign_in as raw_sign_in
from modules.privacy import services
from modules.privacy.models import PrivacyNotice


def sign_in(client, user, portal=None):
    """Sign a person in past the two-step gate, having already read the current privacy notice (so the notice page does not get in the way)."""
    if user is not None:
        services.acknowledge(user)
    raw_sign_in(client, user, portal)


@pytest.fixture(autouse=True)
def clean_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def notice(db):
    return PrivacyNotice.objects.create(version="1.0", title="Privacy notice", body="## Hello\n\nThis is the notice text for the tests, long enough.", is_current=True)


@pytest.fixture
def officer(make_user):
    return make_user("dpo@test.example", "faculty", "data_protection_officer", first_name="Dipti")


@pytest.fixture
def officer2(make_user):
    return make_user("dpo2@test.example", "faculty", "data_protection_officer", first_name="Dev")


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dina")


def born(years, days=0):
    """A date of birth that makes a person `years` old, plus or minus `days` (positive days: the birthday is still ahead)."""
    today = timezone.localdate()
    return today.replace(year=today.year - years) + datetime.timedelta(days=days)


@pytest.fixture
def world(make_user, structure, faculty, student, venue):
    """One person for each role column of the permission matrix (core/tests/matrix_world.py)."""
    from core.tests.matrix_world import build_world

    return build_world(make_user, structure, faculty, student, venue)
