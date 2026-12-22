"""A page made private in /cms/ is not listed on the public home page, the events page or the admissions page."""
import datetime

import pytest
from django.utils import timezone
from wagtail.models import PageViewRestriction

from modules.website.models import AdmissionCyclePage, AdmissionIndexPage, EventIndexPage, EventPage
from modules.website.selectors import home_context

TODAY = timezone.localdate()


@pytest.fixture
def events(site):
    home = site.root_page
    index = home.add_child(instance=EventIndexPage(title="Events", slug="events"))
    for slug, title in (("open-seminar", "Open seminar on analytics"), ("closed-meeting", "Closed meeting on a disciplinary case")):
        page = index.add_child(instance=EventPage(title=title, slug=slug, kind="seminar", starts_on=TODAY + datetime.timedelta(days=2),
                                                  ends_on=TODAY + datetime.timedelta(days=2), venue="Dean's office"))
        page.save_revision().publish()
    return index


@pytest.fixture
def cycles(site):
    index = site.root_page.add_child(instance=AdmissionIndexPage(title="Admissions", slug="admissions"))
    for slug, title in (("open-round", "MBA 2026-28 open round"), ("staff-round", "Staff only round")):
        page = index.add_child(instance=AdmissionCyclePage(title=title, slug=slug, programmes_label="MBA"))
        page.save_revision().publish()
    return index


def make_private(slug):
    from wagtail.models import Page

    PageViewRestriction.objects.create(page=Page.objects.get(slug=slug), restriction_type=PageViewRestriction.LOGIN)


def test_a_private_event_is_not_on_the_events_page_or_the_home_page(client, events):
    make_private("closed-meeting")
    listing = client.get(events.url).content.decode()
    assert "Open seminar on analytics" in listing and "Closed meeting on a disciplinary case" not in listing
    assert [e.title for e in home_context(client.get("/").wsgi_request)["events"]] == ["Open seminar on analytics"]


def test_a_public_event_is_listed_in_both_places(client, events):
    listing = client.get(events.url).content.decode()
    assert "Open seminar on analytics" in listing and "Closed meeting on a disciplinary case" in listing
    assert len(home_context(client.get("/").wsgi_request)["events"]) == 2


def test_a_private_admission_round_is_not_on_the_admissions_page_or_the_home_page(client, cycles):
    make_private("staff-round")
    listing = client.get(cycles.url).content.decode()
    assert "MBA 2026-28 open round" in listing and "Staff only round" not in listing
    assert [c.title for c in home_context(client.get("/").wsgi_request)["cycles"]] == ["MBA 2026-28 open round"]


def test_a_private_page_still_opens_for_the_sign_in_it_asks_for(client, events):
    make_private("closed-meeting")
    response = client.get(EventPage.objects.get(slug="closed-meeting").url)
    assert response.status_code == 302  # sent to sign in, as before: only the listing changed
