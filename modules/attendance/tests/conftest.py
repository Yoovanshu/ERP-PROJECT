"""The `cast` fixture: the teachers, coordinators and outsiders the permission tests need (see modules/academics/tests/cast.py)."""
import pytest

from modules.academics.tests.cast import make_cast


@pytest.fixture
def cast(structure, faculty, student, make_user):
    return make_cast(make_user, structure, faculty, student)
