"""Fixtures shared by the sign-in and session tests."""
import pytest
from django.core.cache import cache


@pytest.fixture(autouse=True)
def clean_cache():
    """Counters and locks live in the cache; every test starts and ends with an empty one."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def limits(settings):
    """limits(login_account={"limit": 3, "seconds": 900}) changes some rate limits for one test and keeps the rest."""

    def _set(**changes):
        settings.FCB_RATE_LIMITS = {**settings.FCB_RATE_LIMITS, **changes}

    return _set


@pytest.fixture
def person(make_user):
    """An ordinary account (a student) that signs in with PASSWORD from core/tests/helpers.py."""
    return make_user("pat@test.example", "student", first_name="Pat")


@pytest.fixture
def demo_people(db, roles, settings):
    """The demo database as `seed_demo` makes it (every module except the public website, which needs the page tree migrations make):
    {email: User} for the ten demo people, such as demo_people["student@fcb.example"]."""
    from io import StringIO

    from django.core.management import call_command

    from core.demo import PERSONAS
    from core.models import User
    from core.modules import registry

    settings.FCB = {**settings.FCB, "DEMO_MODE": True}
    call_command("seed_demo", "--only", *[m.key for m in registry.all() if m.key != "website"], stdout=StringIO())
    return {p["email"]: User.objects.get(email=p["email"]) for p in PERSONAS}


@pytest.fixture
def officer(make_user):
    """An active data protection officer (the only kind of person who may anonymise someone)."""
    return make_user("dpo@test.example", "faculty", "data_protection_officer", first_name="Dipti")


@pytest.fixture
def world(make_user, structure, faculty, student, venue):
    """One person for each role column of the permission matrix, and people whose role has ended (core/tests/matrix_world.py)."""
    from .matrix_world import build_world

    return build_world(make_user, structure, faculty, student, venue)
