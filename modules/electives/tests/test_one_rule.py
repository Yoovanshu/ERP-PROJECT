"""There is one way places are given, and no screen offers another (the form once listed four that the program treated alike)."""
import datetime

import pytest
from django.urls import reverse
from django.utils import timezone

from modules.academics.models import Course, CourseOffering
from modules.electives import services
from modules.electives.forms import WindowForm
from modules.electives.models import ElectiveOption, ElectiveWindow

GONE = ("First come, first served", "Merit", "Coordinator decides")


@pytest.fixture
def old_window(structure):
    """A window saved before the choice was removed, with "merit" in the column."""
    item = ElectiveWindow.objects.create(title="Old electives", term=structure["term"], programme=structure["programme"], rule="merit", status="closed",
                                         opens_at=timezone.now() - datetime.timedelta(days=5), closes_at=timezone.now() - datetime.timedelta(days=1),
                                         picks=1, min_choices=1, max_choices=2)
    item.batches.set([structure["batch"]])
    course = Course.objects.create(code="EL1", title="Elective 1", course_type="programme_elective")
    ElectiveOption.objects.create(window=item, offering=CourseOffering.objects.create(course=course, term=structure["term"]), capacity=5)
    return item


def test_the_form_does_not_offer_a_rule_the_program_does_not_have(office, client):
    assert "rule" not in WindowForm(user=office).fields
    client.force_login(office)
    page = client.get(reverse("electives:window_new")).content.decode()
    assert "the earlier submission gets the place" in page and not any(text in page for text in GONE)


def test_a_window_saved_with_an_old_rule_shows_what_really_happens_and_keeps_its_row(old_window, office, client):
    client.force_login(office)
    for address in (reverse("electives:windows"), reverse("electives:window", args=[old_window.pk])):
        page = client.get(address).content.decode()
        assert "Preference order, then capacity" in page and not any(text in page for text in GONE)
    old_window.refresh_from_db()
    assert old_window.rule == "merit"  # the old value is history: nothing rewrites it


def test_a_window_saved_with_an_old_rule_can_still_be_allocated(old_window, student):
    assert services.allocate(old_window) == {"placed": 1, "first_choice": 0, "unranked": 1}
