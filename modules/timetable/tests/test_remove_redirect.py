"""Removing a class from a draft goes back to a page of this site, never to an address another site posted.

The Remove button posts a hidden `next` field. The view used to redirect to whatever it held, so a crafted form on another site could send a coordinator who
pressed "Remove" to a page of the attacker's choosing right after a real change.
"""
import datetime

import pytest
from django.urls import reverse

from modules.timetable import services
from modules.timetable.models import Period, TimetableEntry


@pytest.fixture
def periods(db):
    return [Period.objects.create(label="P1", starts_at=datetime.time(8, 0), ends_at=datetime.time(9, 0), order=1)]


@pytest.fixture
def placed(structure, cast, periods):
    version = services.create_version(structure["term"], "MBA draft", structure["term"].starts_on, user=cast.coordinator, programme=structure["programme"])
    entry, problems = services.add_entry(version, 1, periods[0], structure["group"], user=cast.coordinator)
    assert entry and not problems
    return version, entry


def remove(client, version, entry, **data):
    return client.post(reverse("timetable:entry_remove", args=[version.pk, entry.pk]), data)


@pytest.mark.parametrize("target", ["https://attacker.example/phish", "//attacker.example/phish", "http://attacker.example", "javascript:alert(1)", "\\\\attacker.example"])
def test_a_next_address_of_another_site_is_ignored_and_the_class_is_still_removed(client, cast, placed, target):
    version, entry = placed
    client.force_login(cast.coordinator)
    response = remove(client, version, entry, next=target)
    assert response.status_code == 302 and response["Location"] == reverse("timetable:versions")
    assert not TimetableEntry.objects.filter(pk=entry.pk).exists()


def test_a_next_address_on_this_site_is_still_followed(client, cast, placed):
    version, entry = placed
    client.force_login(cast.coordinator)
    here = reverse("timetable:version", args=[version.pk]) + "?week=2"
    response = remove(client, version, entry, next=here)
    assert response.status_code == 302 and response["Location"] == here
    assert not TimetableEntry.objects.filter(pk=entry.pk).exists()


def test_with_no_next_address_it_goes_to_the_list_of_drafts(client, cast, placed):
    version, entry = placed
    client.force_login(cast.coordinator)
    assert remove(client, version, entry)["Location"] == reverse("timetable:versions")


def test_someone_who_may_not_edit_the_draft_still_cannot_remove_the_class(client, cast, placed):
    version, entry = placed
    client.force_login(cast.other_coordinator)
    assert remove(client, version, entry, next="/portal/").status_code == 403
    assert TimetableEntry.objects.filter(pk=entry.pk).exists()
