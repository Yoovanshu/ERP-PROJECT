"""Elective windows: a coordinator runs windows of their own programmes, office staff run any, the Dean only reads."""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent
from modules.academics.models import Course, CourseOffering
from modules.electives import rules, services, windows
from modules.electives.forms import WindowForm
from modules.electives.models import ElectiveAllocation, ElectiveOption, ElectiveWindow


@pytest.fixture
def courses(db):
    return [Course.objects.create(code=f"EL{i}", title=f"Elective {i}", course_type="programme_elective") for i in (1, 2)]


@pytest.fixture
def mba_window(structure, courses):
    """A draft window of MBA (BA), with two options."""
    item = ElectiveWindow.objects.create(title="MBA electives", term=structure["term"], programme=structure["programme"], status="draft",
                                         opens_at=timezone.now() - datetime.timedelta(days=1), closes_at=timezone.now() + datetime.timedelta(days=3),
                                         picks=1, min_choices=1, max_choices=2)
    item.batches.set([structure["batch"]])
    for course in courses:
        ElectiveOption.objects.create(window=item, offering=CourseOffering.objects.create(course=course, term=structure["term"], programme=structure["programme"]), capacity=5)
    return item


@pytest.fixture
def shared_window(structure, courses):
    """A shared elective that belongs to no programme."""
    item = ElectiveWindow.objects.create(title="Shared electives", term=structure["term"], programme=None, status="draft",
                                         opens_at=timezone.now(), closes_at=timezone.now() + datetime.timedelta(days=3), picks=1, min_choices=1, max_choices=2)
    item.batches.set([structure["batch"]])
    return item


def form_data(structure, courses, **changes):
    data = {"title": "New window", "term": structure["term"].pk, "programme": structure["programme"].pk, "batches": [structure["batch"].pk],
            "basket": "", "instructions": "", "opens_at": "2026-10-20T09:00", "closes_at": "2026-10-25T17:00",
            "min_choices": 1, "max_choices": 2, "picks": 1, "courses": [c.pk for c in courses], "capacity": 30}
    data.update(changes)
    return data


def save(user, structure, courses, window=None, **changes):
    before = windows.snapshot(window)
    form = WindowForm(form_data(structure, courses, **changes), instance=window, user=user)
    return form, form.is_valid() and windows.save_window(form, user, before)


# --- creating and editing ----------------------------------------------------------------------

def test_a_coordinator_creates_a_window_for_their_programme_and_its_batch(structure, courses, cast):
    form, saved = save(cast.coordinator, structure, courses)
    assert saved and saved.programme == structure["programme"] and list(saved.batches.all()) == [structure["batch"]] and saved.options.count() == 2


def test_a_coordinator_cannot_name_a_programme_they_do_not_run(structure, courses, cast):
    form, saved = save(cast.coordinator, structure, courses, programme=structure["mcom"].pk)
    assert not saved and "programme" in form.errors
    assert not ElectiveWindow.objects.exists()


def test_a_coordinator_cannot_pick_the_batch_of_another_programme(structure, courses, cast):
    form, saved = save(cast.coordinator, structure, courses, batches=[structure["mcom_batch"].pk])
    assert not saved and "batches" in form.errors


def test_a_coordinator_must_name_a_programme(structure, courses, cast):
    form, saved = save(cast.coordinator, structure, courses, programme="")
    assert not saved and "programme" in form.errors


def test_the_service_refuses_a_programme_the_form_was_not_asked_to_check(structure, courses, cast):
    """Even a form built without the user (a bug elsewhere) cannot get a coordinator past the service."""
    form = WindowForm(form_data(structure, courses, programme=structure["mcom"].pk, batches=[structure["mcom_batch"].pk]))
    assert form.is_valid()
    with pytest.raises(PermissionDenied):
        windows.save_window(form, cast.coordinator, None)


def test_office_staff_create_windows_for_any_programme_or_for_none(structure, courses, cast):
    form, saved = save(cast.office, structure, courses, programme=structure["mcom"].pk, batches=[structure["mcom_batch"].pk])
    assert saved and saved.programme == structure["mcom"]
    form, saved = save(cast.office, structure, courses, programme="", batches=[structure["batch"].pk, structure["mcom_batch"].pk])
    assert saved and saved.programme is None


@pytest.mark.parametrize("who", ["dean", "admin", "outsider", "instructor", "ended_coordinator"])
def test_nobody_else_creates_a_window(structure, courses, cast, who):
    person = getattr(cast, who)
    person = getattr(person, "user", person)
    assert not rules.can_create(person)
    form = WindowForm(form_data(structure, courses), user=person)
    if form.is_valid():
        with pytest.raises(PermissionDenied):
            windows.save_window(form, person, None)
    assert not ElectiveWindow.objects.exists()


def test_a_coordinator_edits_their_window_and_the_audit_log_has_before_and_after(structure, courses, cast, mba_window):
    form, saved = save(cast.coordinator, structure, courses, window=mba_window, title="Renamed electives")
    assert saved.title == "Renamed electives"
    event = AuditEvent.objects.filter(object_type="electives.ElectiveWindow", object_id=str(mba_window.pk)).latest("at")
    assert event.changes["before"]["title"] == "MBA electives" and event.changes["after"]["title"] == "Renamed electives"
    assert event.actor == cast.coordinator


def test_a_coordinator_cannot_edit_the_window_of_another_programme_or_a_shared_one(structure, courses, cast, mba_window, shared_window):
    for window in (mba_window, shared_window):
        with pytest.raises(PermissionDenied):
            save(cast.other_coordinator, structure, courses, window=window, programme=structure["mcom"].pk, batches=[structure["mcom_batch"].pk])
    with pytest.raises(PermissionDenied):
        save(cast.coordinator, structure, courses, window=shared_window)
    mba_window.refresh_from_db()
    assert mba_window.title == "MBA electives"


def test_a_window_that_has_closed_is_not_edited(structure, courses, cast, mba_window):
    ElectiveWindow.objects.filter(pk=mba_window.pk).update(status="allocated")
    mba_window.refresh_from_db()
    with pytest.raises(services.ElectiveProblem):
        save(cast.office, structure, courses, window=mba_window)


# --- running a window ------------------------------------------------------------------------------

@pytest.mark.parametrize("who", ["coordinator", "office"])
def test_the_coordinator_and_office_staff_open_and_close(cast, mba_window, who):
    person = getattr(cast, who)
    windows.change_status(mba_window, "open", person)
    assert mba_window.status == "open"
    windows.change_status(mba_window, "close", person)
    assert mba_window.status == "closed"


@pytest.mark.parametrize("who", ["other_coordinator", "ended_coordinator", "dean", "admin", "outsider", "instructor"])
def test_nobody_else_runs_a_window(cast, mba_window, student, who):
    person = getattr(cast, who)
    person = getattr(person, "user", person)
    with pytest.raises(PermissionDenied):
        windows.change_status(mba_window, "open", person)
    ElectiveWindow.objects.filter(pk=mba_window.pk).update(status="closed", closes_at=timezone.now())
    mba_window.refresh_from_db()
    with pytest.raises(PermissionDenied):
        services.allocate(mba_window, person)
    ElectiveWindow.objects.filter(pk=mba_window.pk).update(status="allocated")
    mba_window.refresh_from_db()
    with pytest.raises(PermissionDenied):
        services.publish(mba_window, person)
    assert mba_window.status == "allocated"


def test_a_window_that_belongs_to_no_programme_is_run_by_office_staff_only(cast, shared_window):
    with pytest.raises(PermissionDenied):
        windows.change_status(shared_window, "open", cast.coordinator)
    assert windows.change_status(shared_window, "open", cast.office).status == "open"


def test_a_move_is_refused_to_everyone_but_the_coordinator_and_the_office_and_is_audited(cast, mba_window, student):
    first, second = list(mba_window.options.all())
    allocation = ElectiveAllocation.objects.create(window=mba_window, student=student, option=first, method="auto")
    for person in (cast.other_coordinator, cast.dean, cast.admin):
        with pytest.raises(PermissionDenied):
            services.move(allocation, second, person)
    services.move(allocation, second, cast.coordinator)
    event = AuditEvent.objects.filter(object_type="electives.ElectiveAllocation", object_id=str(allocation.pk)).latest("at")
    assert event.changes["before"]["option"] == str(first) and event.changes["after"] == {"option": str(second), "method": "manual"}


def test_status_changes_are_audited_with_before_and_after(cast, mba_window):
    windows.change_status(mba_window, "open", cast.coordinator)
    event = AuditEvent.objects.filter(object_type="electives.ElectiveWindow", object_id=str(mba_window.pk)).latest("at")
    assert event.changes["before"]["status"] == "draft" and event.changes["after"]["status"] == "open"


def test_the_state_machine_refuses_odd_steps(cast, mba_window):
    with pytest.raises(services.ElectiveProblem):
        windows.change_status(mba_window, "close", cast.coordinator)  # not open yet
    ElectiveWindow.objects.filter(pk=mba_window.pk).update(status="published")
    mba_window.refresh_from_db()
    with pytest.raises(services.ElectiveProblem):
        windows.change_status(mba_window, "open", cast.coordinator)


# --- the pages --------------------------------------------------------------------------------------

def test_the_list_shows_each_role_only_its_windows(client, cast, mba_window, shared_window):
    url = reverse("electives:windows")
    for person, shown in ((cast.coordinator, {"MBA electives"}), (cast.other_coordinator, set()), (cast.office, {"MBA electives", "Shared electives"}),
                          (cast.dean, {"MBA electives", "Shared electives"})):
        client.force_login(person)
        html = client.get(url).content.decode()
        assert {t for t in ("MBA electives", "Shared electives") if t in html} == shown
    for person in (cast.admin, cast.outsider, cast.instructor.user, cast.ended_coordinator):
        client.force_login(person)
        assert client.get(url).status_code == 403


def test_the_dean_reads_a_window_but_cannot_change_it(client, cast, mba_window):
    page = reverse("electives:window", args=[mba_window.pk])
    client.force_login(cast.dean)
    html = client.get(page).content.decode()
    assert "Open now" not in html and "New window" not in client.get(reverse("electives:windows")).content.decode()
    assert client.post(page, {"action": "open"}).status_code == 403
    assert client.get(reverse("electives:window_new")).status_code == 403
    assert client.get(reverse("electives:window_edit", args=[mba_window.pk])).status_code == 403
    mba_window.refresh_from_db()
    assert mba_window.status == "draft"


def test_a_coordinator_opens_their_window_through_the_page_and_not_another_programmes(client, cast, mba_window):
    page = reverse("electives:window", args=[mba_window.pk])
    client.force_login(cast.other_coordinator)
    assert client.get(page).status_code == 403 and client.post(page, {"action": "open"}).status_code == 403
    client.force_login(cast.coordinator)
    assert client.post(page, {"action": "open"}).status_code == 302
    mba_window.refresh_from_db()
    assert mba_window.status == "open"


def test_a_coordinator_cannot_open_the_form_for_a_shared_window(client, cast, shared_window):
    client.force_login(cast.coordinator)
    assert client.get(reverse("electives:window_edit", args=[shared_window.pk])).status_code == 403
    assert client.get(reverse("electives:window", args=[shared_window.pk])).status_code == 403


def test_the_new_window_form_offers_a_coordinator_only_their_programme(client, cast, structure):
    client.force_login(cast.coordinator)
    html = client.get(reverse("electives:window_new")).content.decode()
    assert "MBA (BA)" in html and "M.Com" not in html.split('name="programme"')[1].split("</select>")[0]
