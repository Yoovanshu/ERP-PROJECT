"""On a scholar's page the schedule form keeps its state in Alpine; a posted value that is not a valid choice must not leave the JavaScript string it is printed in."""
import html
import re

import pytest
from django.urls import reverse

from modules.phd.models import PhDScholar, Supervision

HOSTILE = "x'}); alert(document.domain); ({a:'"


@pytest.fixture
def scholar(student, faculty):
    item = PhDScholar.objects.create(student=student, stage="research", research_area="Finance", tentative_title="Saving among gig workers")
    Supervision.objects.create(scholar=item, faculty=faculty, role="supervisor")
    return item


@pytest.fixture
def coordinator(make_user):
    return make_user("phdc@test.example", "faculty", "phd_coordinator", first_name="Priya")


def state_of(page):
    found = re.search(r'x-data="(formState\(\{ kind: .*?\))"', page)
    assert found, "no schedule form state on the page"
    return html.unescape(found.group(1))


def test_a_posted_kind_that_is_not_a_choice_cannot_leave_the_string_it_is_printed_in(scholar, coordinator, client):
    client.force_login(coordinator)
    page = client.post(reverse("phd:scholar", args=[scholar.pk]), {"action": "schedule", "kind": HOSTILE, "day": "x", "time": "x", "venue": "x"}).content.decode()
    state = state_of(page)
    assert "'}); alert" not in state and "\\u0027" in state and "alert(document.domain)" in state


def test_the_schedule_form_starts_on_the_default_kind(scholar, coordinator, client):
    client.force_login(coordinator)
    assert "kind: 'drc'" in state_of(client.get(reverse("phd:scholar", args=[scholar.pk])).content.decode())
