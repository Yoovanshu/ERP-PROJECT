"""Timetable drafts: a coordinator builds drafts for their own programmes, only office staff fill and publish, the Dean reads."""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent
from modules.timetable import autofill, rules, services
from modules.timetable.models import ClassSession, Period, TimetableEntry, TimetableVersion


@pytest.fixture
def periods(db):
    return [Period.objects.create(label=f"P{i}", starts_at=datetime.time(8 + 2 * i, 0), ends_at=datetime.time(9 + 2 * i, 0), order=i) for i in (1, 2, 3)]


@pytest.fixture
def mcom_group(structure):
    """A class group of M.Com, in a section of its own."""
    from modules.academics.models import Course, CourseOffering, Section, TeachingGroup

    offering = CourseOffering.objects.create(course=Course.objects.create(code="MCOM101", title="Corporate Law"), term=structure["term"], programme=structure["mcom"])
    group = TeachingGroup.objects.create(offering=offering, label="M.Com B")
    group.sections.add(Section.objects.create(batch=structure["mcom_batch"], label="B", capacity=40))
    return group


def draft(structure, cast, programme=None, label="Draft"):
    return services.create_version(structure["term"], label, structure["term"].starts_on, user=cast.office, programme=programme)


# --- starting a draft ---------------------------------------------------------------------------

def test_a_coordinator_starts_a_draft_for_their_own_programme(structure, cast):
    version = services.create_version(structure["term"], "MBA draft", structure["term"].starts_on, user=cast.coordinator, programme=structure["programme"])
    assert version.programme == structure["programme"] and version.created_by == cast.coordinator and version.status == "draft"


def test_a_coordinator_cannot_start_a_draft_for_another_programme_or_for_the_whole_department(structure, cast):
    for programme in (structure["mcom"], None):
        with pytest.raises(PermissionDenied):
            services.create_version(structure["term"], "Not mine", structure["term"].starts_on, user=cast.coordinator, programme=programme)
    assert not TimetableVersion.objects.exists()


def test_office_staff_start_any_draft(structure, cast):
    for programme in (structure["programme"], structure["mcom"], None):
        assert services.create_version(structure["term"], "Any", structure["term"].starts_on, user=cast.office, programme=programme)


@pytest.mark.parametrize("who", ["dean", "admin", "outsider", "instructor", "ended_coordinator"])
def test_nobody_else_starts_a_draft(structure, cast, who):
    person = getattr(cast, who)
    with pytest.raises(PermissionDenied):
        services.create_version(structure["term"], "No", structure["term"].starts_on, user=getattr(person, "user", person), programme=structure["programme"])


def test_starting_a_draft_is_audited(structure, cast):
    version = draft(structure, cast, structure["programme"])
    event = AuditEvent.objects.filter(object_type="timetable.TimetableVersion", object_id=str(version.pk)).latest("at")
    assert event.changes["before"] is None and event.changes["after"]["programme"] == "MBA (BA)"


def test_a_copy_for_a_programme_holds_only_that_programmes_classes(structure, cast, periods, mcom_group):
    whole = draft(structure, cast)
    services.add_entry(whole, 1, periods[0], structure["group"], user=cast.office)
    services.add_entry(whole, 2, periods[0], mcom_group, user=cast.office)
    services.publish(whole, cast.office)  # a coordinator copies what has been published, not the office's own draft
    mine = services.create_version(structure["term"], "MBA copy", structure["term"].starts_on, copy_from=whole, user=cast.coordinator, programme=structure["programme"])
    assert [e.group for e in mine.entries.all()] == [structure["group"]]


# --- who sees which draft ---------------------------------------------------------------------------

def test_a_coordinator_sees_only_the_drafts_of_their_own_programmes(structure, cast):
    mine, theirs, whole = draft(structure, cast, structure["programme"]), draft(structure, cast, structure["mcom"]), draft(structure, cast)
    assert [rules.can_see_version(cast.coordinator, v) for v in (mine, theirs, whole)] == [True, False, False]
    assert [rules.can_see_version(cast.other_coordinator, v) for v in (mine, theirs, whole)] == [False, True, False]
    assert all(rules.can_see_version(cast.office, v) and rules.can_see_version(cast.dean, v) for v in (mine, theirs, whole))
    assert not any(rules.can_see_version(person, v) for person in (cast.admin, cast.outsider, cast.ended_coordinator) for v in (mine, theirs, whole))


def test_the_list_page_shows_a_coordinator_only_their_drafts(client, structure, cast):
    draft(structure, cast, structure["programme"], label="MBA draft")
    draft(structure, cast, structure["mcom"], label="MCOM draft")
    draft(structure, cast, None, label="WHOLE draft")
    url = reverse("timetable:versions")
    client.force_login(cast.coordinator)
    html = client.get(url).content.decode()
    assert "MBA draft" in html and "MCOM draft" not in html and "WHOLE draft" not in html
    for person in (cast.office, cast.dean):
        client.force_login(person)
        html = client.get(url).content.decode()
        assert "MBA draft" in html and "MCOM draft" in html and "WHOLE draft" in html


def test_a_coordinator_cannot_open_another_programmes_draft_or_a_whole_department_draft(client, structure, cast):
    theirs, whole = draft(structure, cast, structure["mcom"]), draft(structure, cast)
    client.force_login(cast.coordinator)
    for version in (theirs, whole):
        assert client.get(reverse("timetable:version", args=[version.pk])).status_code == 403


def test_the_pages_are_refused_to_the_super_admin_students_and_plain_teachers(client, structure, cast):
    version = draft(structure, cast, structure["programme"])
    for person in (cast.admin, cast.outsider, cast.instructor.user, cast.ended_coordinator):
        client.force_login(person)
        assert client.get(reverse("timetable:versions")).status_code == 403
        assert client.get(reverse("timetable:version", args=[version.pk])).status_code == 403


# --- editing a draft ---------------------------------------------------------------------------------

def test_a_coordinator_places_and_removes_classes_of_their_programme_in_their_draft(structure, cast, periods):
    version = draft(structure, cast, structure["programme"])
    entry, problems = services.add_entry(version, 1, periods[0], structure["group"], user=cast.coordinator)
    assert entry and not problems
    services.remove_entry(entry, cast.coordinator)
    assert not TimetableEntry.objects.exists()


def test_a_coordinator_cannot_place_a_class_of_another_programme(structure, cast, periods, mcom_group):
    version = draft(structure, cast, structure["programme"])
    with pytest.raises(PermissionDenied):
        services.add_entry(version, 1, periods[0], mcom_group, user=cast.coordinator)
    assert not TimetableEntry.objects.exists()


def test_a_coordinator_cannot_edit_another_draft_or_a_whole_department_draft(structure, cast, periods):
    theirs, whole = draft(structure, cast, structure["mcom"]), draft(structure, cast)
    for version in (theirs, whole):
        with pytest.raises(PermissionDenied):
            services.add_entry(version, 1, periods[0], structure["group"], user=cast.coordinator)


@pytest.mark.parametrize("who", ["dean", "admin", "outsider", "instructor", "ended_coordinator", "other_coordinator"])
def test_nobody_else_edits_a_draft(structure, cast, periods, who):
    version = draft(structure, cast, structure["programme"])
    entry, _ = services.add_entry(version, 1, periods[0], structure["group"], user=cast.office)
    person = getattr(cast, who)
    person = getattr(person, "user", person)
    with pytest.raises(PermissionDenied):
        services.add_entry(version, 2, periods[0], structure["group"], user=person)
    with pytest.raises(PermissionDenied):
        services.remove_entry(entry, person)
    assert TimetableEntry.objects.count() == 1


def test_a_programme_draft_takes_only_that_programmes_classes_even_from_the_office(structure, cast, periods, mcom_group):
    version = draft(structure, cast, structure["programme"])
    with pytest.raises(PermissionDenied):
        services.add_entry(version, 1, periods[0], mcom_group, user=cast.office)


def test_only_office_staff_can_force_a_class_in_over_a_clash(structure, cast, periods, venue):
    version = draft(structure, cast, structure["programme"])
    services.add_entry(version, 1, periods[0], structure["group"], venue=venue, user=cast.coordinator)
    entry, problems = services.add_entry(version, 1, periods[0], cast.group2, venue=venue, user=cast.coordinator, force=True)
    assert entry is None and problems  # the coordinator's "place it anyway" is ignored: the hall is taken
    assert TimetableEntry.objects.count() == 1
    entry, problems = services.add_entry(version, 1, periods[0], cast.group2, venue=venue, user=cast.office, force=True)
    assert entry and problems  # the office may place it anyway


def test_a_published_version_cannot_be_edited(structure, cast, periods):
    version = draft(structure, cast, structure["programme"])
    services.publish(version, cast.office)
    with pytest.raises(ValueError):
        services.add_entry(version, 1, periods[0], structure["group"], user=cast.office)
    assert not rules.can_edit_draft(cast.office, version)


def test_placing_and_removing_a_class_are_audited(structure, cast, periods):
    version = draft(structure, cast, structure["programme"])
    entry, _ = services.add_entry(version, 1, periods[0], structure["group"], user=cast.coordinator)
    services.remove_entry(entry, cast.coordinator)
    events = list(AuditEvent.objects.filter(object_type="timetable.TimetableVersion", object_id=str(version.pk)).order_by("at"))
    assert events[-2].changes["before"] is None and "Monday P1" in events[-2].changes["after"]["entry"]
    assert "Monday P1" in events[-1].changes["before"]["entry"] and events[-1].changes["after"] is None and events[-1].actor == cast.coordinator


def test_the_clash_check_sees_the_classes_other_programmes_keep(structure, cast, periods, mcom_group, venue):
    whole = draft(structure, cast)
    services.add_entry(whole, 1, periods[0], mcom_group, venue=venue, user=cast.office)
    services.publish(whole, cast.office)
    mine = draft(structure, cast, structure["programme"])
    entry, problems = services.add_entry(mine, 1, periods[0], structure["group"], venue=venue, user=cast.coordinator)
    assert entry is None and any("Hall 1 already has MCOM101" in p for p in problems)  # the hall is kept by another programme's published class
    entry, problems = services.add_entry(mine, 1, periods[1], structure["group"], venue=venue, user=cast.coordinator)
    assert entry and not problems


# --- fill and publish -----------------------------------------------------------------------------------

@pytest.mark.parametrize("who", ["coordinator", "dean", "admin", "outsider", "instructor", "other_coordinator"])
def test_only_office_staff_fill_and_publish(structure, cast, periods, who):
    version = draft(structure, cast, structure["programme"])
    services.add_entry(version, 1, periods[0], structure["group"], user=cast.office)
    person = getattr(cast, who)
    person = getattr(person, "user", person)
    with pytest.raises(PermissionDenied):
        services.publish(version, person)
    with pytest.raises(PermissionDenied):
        autofill.auto_fill(version, user=person)
    version.refresh_from_db()
    assert version.status == "draft" and not ClassSession.objects.exists()


def test_office_staff_fill_and_publish_and_it_is_audited(structure, cast, periods, venue):
    version = draft(structure, cast, structure["programme"])
    placed, _ = autofill.auto_fill(version, user=cast.office)
    assert placed >= 1
    count, _ = services.publish(version, cast.office)
    version.refresh_from_db()
    assert version.status == "published" and version.published_by == cast.office and count > 0
    event = AuditEvent.objects.filter(object_type="timetable.TimetableVersion", object_id=str(version.pk), action="publish").get()
    assert event.changes["before"] == {"status": "draft"} and event.changes["after"]["status"] == "published"


def test_a_programme_draft_replaces_only_that_programmes_classes(structure, cast, periods, mcom_group, venue):
    whole = draft(structure, cast)
    services.add_entry(whole, 1, periods[0], structure["group"], venue=venue, user=cast.office)
    services.add_entry(whole, 2, periods[1], mcom_group, venue=venue, user=cast.office)
    services.publish(whole, cast.office)
    mba_before = ClassSession.objects.filter(group=structure["group"], status="scheduled", starts_at__gt=timezone.now()).count()
    mcom_before = ClassSession.objects.filter(group=mcom_group, status="scheduled", starts_at__gt=timezone.now()).count()
    assert mba_before and mcom_before
    mine = draft(structure, cast, structure["programme"])
    services.add_entry(mine, 3, periods[2], structure["group"], venue=venue, user=cast.coordinator)
    services.publish(mine, cast.office)
    assert ClassSession.objects.filter(group=mcom_group, status="scheduled", starts_at__gt=timezone.now()).count() == mcom_before  # untouched
    assert not ClassSession.objects.filter(group=structure["group"], origin_entry__version=whole, status="scheduled", starts_at__gt=timezone.now()).exists()
    assert ClassSession.objects.filter(group=structure["group"], origin_entry__version=mine, status="scheduled").exists()
    whole.refresh_from_db()
    assert whole.status == "published"  # it still holds the other programmes' classes


def test_a_whole_department_draft_replaces_the_whole_timetable(structure, cast, periods, mcom_group, venue):
    first = draft(structure, cast)
    services.add_entry(first, 1, periods[0], mcom_group, venue=venue, user=cast.office)
    services.publish(first, cast.office)
    second = draft(structure, cast, label="Second")
    services.add_entry(second, 2, periods[0], structure["group"], venue=venue, user=cast.office)
    services.publish(second, cast.office)
    first.refresh_from_db()
    assert first.status == "superseded"
    assert not ClassSession.objects.filter(group=mcom_group, status="scheduled", starts_at__gt=timezone.now()).exists()


# --- the pages ------------------------------------------------------------------------------------------

def test_the_dean_reads_drafts_and_changes_none(client, structure, cast, periods):
    version = draft(structure, cast, structure["programme"])
    client.force_login(cast.dean)
    html = client.get(reverse("timetable:version", args=[version.pk])).content.decode()
    assert "Publish timetable" not in html and "Fill empty slots" not in html and "Add a class here" not in html
    place = reverse("timetable:entry_new", args=[version.pk]) + f"?weekday=1&period={periods[0].pk}"
    assert client.get(place).status_code == 403
    assert client.post(reverse("timetable:version_publish", args=[version.pk])).status_code == 403
    assert client.post(reverse("timetable:version_fill", args=[version.pk])).status_code == 403
    assert client.post(reverse("timetable:versions"), {"label": "Dean draft", "effective_from": "2026-10-20", "programme": structure["programme"].pk}).status_code == 403
    version.refresh_from_db()
    assert version.status == "draft"


def test_a_coordinator_cannot_publish_or_fill_through_the_pages(client, structure, cast, periods):
    version = draft(structure, cast, structure["programme"])
    client.force_login(cast.coordinator)
    assert client.post(reverse("timetable:version_publish", args=[version.pk])).status_code == 403
    assert client.post(reverse("timetable:version_fill", args=[version.pk])).status_code == 403
    html = client.get(reverse("timetable:version", args=[version.pk])).content.decode()
    assert "Publish timetable" not in html and "Add a class here" in html


def test_a_coordinator_starts_a_draft_through_the_page(client, structure, cast):
    client.force_login(cast.coordinator)
    response = client.post(reverse("timetable:versions"), {"label": "My draft", "effective_from": "2026-10-20", "programme": structure["programme"].pk})
    assert response.status_code == 302
    assert TimetableVersion.objects.get().programme == structure["programme"]
    assert client.post(reverse("timetable:versions"), {"label": "Other", "effective_from": "2026-10-20", "programme": structure["mcom"].pk}).status_code == 200  # form error
    assert TimetableVersion.objects.count() == 1


def test_the_published_grid_shows_a_coordinator_only_their_programmes(client, structure, cast, periods, mcom_group, venue):
    whole = draft(structure, cast)
    services.add_entry(whole, 1, periods[0], structure["group"], venue=venue, user=cast.office)
    services.add_entry(whole, 2, periods[1], mcom_group, venue=venue, user=cast.office)
    services.publish(whole, cast.office)
    url = reverse("timetable:version", args=[whole.pk]) + f"?by=venue&id={venue.pk}"  # the hall holds one class of each programme
    client.force_login(cast.coordinator)
    html = client.get(url).content.decode()
    assert "MBABACC303" in html and "MCOM101" not in html
    for person in (cast.office, cast.dean):
        client.force_login(person)
        html = client.get(url).content.decode()
        assert "MBABACC303" in html and "MCOM101" in html
