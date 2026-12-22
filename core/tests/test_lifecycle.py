"""Leavers: offboarding switches the account off, ends every role and every session, keeps every record and is audited; a leaving can be
scheduled; an account can be switched on again without its old roles. Refusals: yourself, the last super admin, people the viewer may not manage."""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core import invitations, lifecycle, roles
from core.models import AuditEvent, Invitation, Notification, Offboarding, RoleAssignment, User


def tomorrow():
    return timezone.localdate() + datetime.timedelta(days=1)


@pytest.fixture
def people(make_user):
    return {
        "office": make_user("office@test.example", "office_staff", first_name="Neha"),
        "office2": make_user("office2@test.example", "office_staff", first_name="Divya"),
        "dean": make_user("dean@test.example", "dean", first_name="Dara"),
        "dean2": make_user("dean2@test.example", "dean", first_name="Dev"),
        "admin": make_user("admin@test.example", "super_admin", first_name="Asha"),
        "admin2": make_user("admin2@test.example", "super_admin", first_name="Ira"),
    }


def role_keys(user):
    """The roles that count today, read fresh from the database."""
    today = timezone.localdate()
    return {row.role_id for row in RoleAssignment.objects.filter(user=user) if row.valid_until is None or row.valid_until >= today}


def coordinator(make_user, email="pc@test.example"):
    """A faculty member who is also a programme coordinator (a sensitive role)."""
    user = make_user(email, "faculty")
    RoleAssignment.objects.create(user=user, role_id="programme_coordinator", scope_type="programme", scope_id="1")
    return user


# --- offboarding now ------------------------------------------------------------------------------------

def test_offboarding_switches_the_account_off_ends_every_role_and_every_session(people, make_user):
    teacher = make_user("teacher@test.example", "faculty", "faculty_advisor", first_name="Tara")
    version = teacher.session_version
    row = lifecycle.offboard(teacher, people["office"], "Left the department", None)
    teacher.refresh_from_db()
    assert teacher.is_active is False and teacher.session_version == version + 1
    assert role_keys(teacher) == set() and not roles.holders("faculty") and not roles.holders("faculty_advisor")
    assert row.state == "done" and row.done_at and row.by == people["office"] and row.reason == "Left the department"
    assert row.leaving_on == timezone.localdate() and row.roles_ended == ["faculty", "faculty_advisor"]
    ended = AuditEvent.objects.filter(action="role_ended", object_id__in=[str(a.pk) for a in teacher.role_assignments.all()])
    assert ended.count() == 2 and all(event.actor == people["office"] for event in ended)  # each role ended through end_role, by the office
    assert AuditEvent.objects.filter(action="sessions_ended", object_id=str(teacher.pk), actor=people["office"]).exists()


def test_offboarding_is_audited_with_before_and_after(people, make_user):
    student = make_user("leaver@test.example", "student", "class_rep")
    lifecycle.offboard(student, people["office"], "Withdrew from the programme")
    event = AuditEvent.objects.filter(object_type="core.User", object_id=str(student.pk), summary__startswith="Offboarded").get()
    assert event.actor == people["office"]
    assert event.changes["before"] == {"is_active": True, "roles": ["class_rep", "student"]}
    assert event.changes["after"]["is_active"] is False and event.changes["after"]["roles"] == []
    assert event.changes["after"]["reason_given"] is True and "Withdrew from the programme" not in f"{event.summary} {event.changes}"


def test_offboarding_keeps_every_record(people, student):
    from modules.people.models import Student

    user = student.user
    assignments = RoleAssignment.objects.filter(user=user).count()
    events = AuditEvent.objects.count()
    lifecycle.offboard(user, people["office"], "Left")
    assert Student.objects.filter(pk=student.pk, user=user).exists() and User.objects.filter(pk=user.pk).exists()
    assert RoleAssignment.objects.filter(user=user).count() == assignments  # ended with a date, never deleted
    assert AuditEvent.objects.count() > events


def test_an_offboarded_person_is_signed_out_and_cannot_sign_in_again(client, people, make_user):
    teacher = make_user("teacher@test.example", "faculty", first_name="Tara")
    client.force_login(teacher)
    assert client.get("/portal/faculty/").status_code == 200
    lifecycle.offboard(teacher, people["office"], "Left")
    response = client.get("/portal/faculty/")
    assert response.status_code == 302 and response["Location"].startswith("/accounts/login/")
    assert client.post("/accounts/login/", {"username": teacher.email, "password": "fcb-test-2026"}).status_code == 200  # refused, back on the form


def test_offboarding_calls_off_a_sign_in_link_still_waiting(people, make_user):
    newcomer = User.objects.create_user(email="never-signed-in@test.example", first_name="Nia")
    invitations.queue_invitations([newcomer], people["office"])
    lifecycle.offboard(newcomer, people["office"], "Offer withdrawn")
    assert Invitation.objects.get(user=newcomer).status == "skipped"


def test_the_dean_offboards_office_staff_and_every_role_ends_even_the_privileged_one(people):
    lifecycle.offboard(people["office2"], people["dean"], "Retired")
    people["office2"].refresh_from_db()
    assert not people["office2"].is_active and role_keys(people["office2"]) == set()
    told = Notification.objects.filter(title="Role ended: Office staff")
    assert told.filter(user=people["admin"]).exists()  # the other side of the pair is told, as for any privileged role


def test_the_super_admin_offboards_anyone_else(people):
    for key in ("office", "dean", "admin2"):
        lifecycle.offboard(people[key], people["admin"], "Moved on")
        people[key].refresh_from_db()
        assert not people[key].is_active


def test_a_reason_is_needed_and_a_second_scheduled_leaving_is_refused(people, make_user):
    teacher = make_user("teacher@test.example", "faculty")
    with pytest.raises(ValueError, match="reason"):
        lifecycle.offboard(teacher, people["office"], "   ")
    lifecycle.offboard(teacher, people["office"], "Contract ends", tomorrow())
    with pytest.raises(ValueError, match="already scheduled"):
        lifecycle.offboard(teacher, people["office"], "Again", tomorrow())
    assert Offboarding.objects.filter(user=teacher).count() == 1


# --- the refusals ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("who", ["office", "dean", "admin"])
def test_nobody_offboards_themselves(people, who):
    with pytest.raises(PermissionDenied, match="own account"):
        lifecycle.offboard(people[who], people[who], "Test")
    people[who].refresh_from_db()
    assert people[who].is_active and not Offboarding.objects.exists()


@pytest.mark.parametrize(("actor", "target"), [("office", "office2"), ("office", "dean"), ("office", "admin"), ("dean", "dean2"), ("dean", "admin")])
def test_nobody_offboards_a_person_the_switch_off_rule_keeps_from_them(people, actor, target):
    with pytest.raises(PermissionDenied):
        lifecycle.offboard(people[target], people[actor], "Test")
    people[target].refresh_from_db()
    assert people[target].is_active and role_keys(people[target])
    assert not Offboarding.objects.exists()


def test_office_staff_cannot_offboard_someone_with_a_sensitive_role(people, make_user):
    pc = coordinator(make_user)
    with pytest.raises(PermissionDenied):
        lifecycle.offboard(pc, people["office"], "Test")
    assert lifecycle.offboard(pc, people["dean"], "Left").state == "done"  # the Dean may
    assert role_keys(pc) == set()


@pytest.mark.parametrize("who", ["student", "faculty"])
def test_a_person_with_no_account_powers_cannot_offboard_anyone(people, make_user, who):
    stranger = make_user(f"{who}@test.example", who)
    target = make_user("target@test.example", "student")
    with pytest.raises(PermissionDenied):
        lifecycle.offboard(target, stranger, "Test")
    assert target.is_active


def test_the_last_active_super_admin_is_never_offboarded(make_user):
    only = make_user("only-admin@test.example", "super_admin")
    other = make_user("other-admin@test.example", "super_admin")
    lifecycle.offboard(other, only, "Left")  # one of two: fine
    other.refresh_from_db()
    assert not other.is_active
    third = make_user("third@test.example", "dean")
    with pytest.raises(ValueError, match="last active super admin"):
        lifecycle.offboard(only, None, "Test")  # even the system cannot
    with pytest.raises(PermissionDenied):
        lifecycle.offboard(only, third, "Test")
    only.refresh_from_db()
    assert only.is_active and role_keys(only) == {"super_admin"}


# --- scheduled leavings ---------------------------------------------------------------------------------

def test_a_future_date_only_schedules_the_leaving(people, make_user):
    teacher = make_user("teacher@test.example", "faculty")
    row = lifecycle.offboard(teacher, people["office"], "Contract ends", tomorrow())
    teacher.refresh_from_db()
    assert row.state == "scheduled" and teacher.is_active and role_keys(teacher) == {"faculty"}
    event = AuditEvent.objects.filter(object_type="core.Offboarding", object_id=str(row.pk)).get()
    assert event.action == "create" and event.changes["after"]["leaving_on"] == tomorrow().isoformat()


def test_a_scheduled_leaving_happens_on_its_day_and_not_before(people, make_user):
    teacher = make_user("teacher@test.example", "faculty")
    lifecycle.offboard(teacher, people["office"], "Contract ends", tomorrow())
    assert lifecycle.run_due_offboardings() == "nothing due"
    teacher.refresh_from_db()
    assert teacher.is_active
    assert lifecycle.run_due_offboardings(today=tomorrow()) == "1 done, 0 could not be done"
    teacher.refresh_from_db()
    row = Offboarding.objects.get(user=teacher)
    assert not teacher.is_active and role_keys(teacher) == set() and row.state == "done" and row.by == people["office"]
    assert AuditEvent.objects.filter(object_id=str(teacher.pk), summary__startswith="Offboarded", actor=people["office"]).exists()
    assert lifecycle.run_due_offboardings(today=tomorrow()) == "nothing due"  # once only


def test_a_scheduled_leaving_that_can_no_longer_be_done_is_marked_and_not_repeated(make_user):
    admin_one = make_user("a1@test.example", "super_admin")
    admin_two = make_user("a2@test.example", "super_admin")
    lifecycle.offboard(admin_two, admin_one, "Moving on", tomorrow())
    lifecycle.offboard(admin_one, admin_two, "Moving on too", tomorrow() + datetime.timedelta(days=1))  # both look fine when scheduled
    lifecycle.run_due_offboardings(today=tomorrow())
    admin_two.refresh_from_db()
    assert not admin_two.is_active
    result = lifecycle.run_due_offboardings(today=tomorrow() + datetime.timedelta(days=1))  # now admin_one would be the last one
    admin_one.refresh_from_db()
    later = Offboarding.objects.get(user=admin_one)
    assert result == "0 done, 1 could not be done" and admin_one.is_active
    assert later.state == "cancelled" and "last active super admin" in later.note
    assert lifecycle.run_due_offboardings(today=tomorrow() + datetime.timedelta(days=1)) == "nothing due"


def test_a_scheduled_leaving_can_be_called_off_by_someone_who_may_manage_the_person(people, make_user):
    teacher = make_user("teacher@test.example", "faculty")
    row = lifecycle.offboard(teacher, people["office"], "Contract ends", tomorrow())
    with pytest.raises(PermissionDenied):
        lifecycle.cancel_scheduled(row, teacher)  # not their own
    lifecycle.cancel_scheduled(row, people["office2"], note="Contract renewed")
    row.refresh_from_db()
    assert row.state == "cancelled" and row.note == "Contract renewed"
    assert lifecycle.run_due_offboardings(today=tomorrow()) == "nothing due"
    teacher.refresh_from_db()
    assert teacher.is_active
    with pytest.raises(ValueError):
        lifecycle.cancel_scheduled(row, people["office"])


# --- switching on again ---------------------------------------------------------------------------------

def test_switching_on_again_does_not_bring_the_old_roles_back(people, make_user):
    teacher = make_user("teacher@test.example", "faculty", "faculty_advisor")
    lifecycle.offboard(teacher, people["office"], "Left")
    lifecycle.reactivate(teacher, people["office2"], "Returned as a visiting teacher")
    teacher.refresh_from_db()
    teacher.clear_role_cache()
    assert teacher.is_active and not teacher.role_keys and role_keys(teacher) == set()
    row = Offboarding.objects.get(user=teacher)
    assert row.reactivated_at and "visiting teacher" in row.note
    event = AuditEvent.objects.filter(object_id=str(teacher.pk), summary__startswith="Account switched on again").get()
    assert event.actor == people["office2"] and event.changes["before"] == {"is_active": False} and event.changes["after"]["is_active"] is True
    assert event.changes["after"]["roles"] == "none brought back"
    from core.services import assign_role

    assign_role(teacher, "faculty", by=people["office"])  # roles are given again on purpose
    assert teacher.has_role("faculty")


def test_switching_on_again_follows_the_same_rule_as_switching_off(people, make_user):
    teacher = make_user("teacher@test.example", "faculty")
    lifecycle.offboard(teacher, people["office"], "Left")
    with pytest.raises(PermissionDenied):
        lifecycle.reactivate(teacher, teacher, "Let me in")  # never your own account
    with pytest.raises(ValueError, match="reason"):
        lifecycle.reactivate(teacher, people["office"], "")
    teacher.refresh_from_db()
    assert not teacher.is_active
    with pytest.raises(ValueError, match="already switched on"):
        lifecycle.reactivate(make_user("on@test.example", "student"), people["office"], "Test")


def test_switching_a_former_dean_on_again_gives_back_no_power(people):
    from core.services import assign_role

    lifecycle.offboard(people["dean"], people["admin"], "Term ended")
    lifecycle.reactivate(people["dean"], people["office"], "Back as a teacher")  # the account holds no role now, so the rule lets the office do it
    people["dean"].refresh_from_db()
    people["dean"].clear_role_cache()
    assert people["dean"].is_active and not people["dean"].has_role("dean") and role_keys(people["dean"]) == set()
    with pytest.raises(PermissionDenied):
        assign_role(people["dean"], "dean", by=people["office"])  # the Dean role comes back only from the super admin, on purpose
    assign_role(people["dean"], "dean", by=people["admin"])
    assert people["dean"].has_role("dean")


# --- the pages ------------------------------------------------------------------------------------------

def person_url(user):
    return reverse("core:settings_person", args=[user.pk])


def test_the_person_page_offboards_with_a_reason(client, people, make_user):
    teacher = make_user("teacher@test.example", "faculty", first_name="Tara")
    client.force_login(people["office"])
    html = client.get(person_url(teacher)).content.decode()
    assert "Offboard" in html and 'value="offboard"' in html
    assert client.post(person_url(teacher), {"action": "offboard", "reason": "", "leaving_on": ""}).status_code == 200  # the form asks again
    teacher.refresh_from_db()
    assert teacher.is_active
    assert client.post(person_url(teacher), {"action": "offboard", "reason": "Left the department", "leaving_on": ""}).status_code == 302
    teacher.refresh_from_db()
    assert not teacher.is_active and Offboarding.objects.get(user=teacher).reason == "Left the department"
    html = client.get(person_url(teacher)).content.decode()
    assert "Switch on again" in html and "Left the department" in html


def test_the_person_page_schedules_and_calls_off_a_leaving(client, people, make_user):
    teacher = make_user("teacher@test.example", "faculty")
    client.force_login(people["office"])
    client.post(person_url(teacher), {"action": "offboard", "reason": "Contract ends", "leaving_on": tomorrow().isoformat()})
    teacher.refresh_from_db()
    row = Offboarding.objects.get(user=teacher)
    assert teacher.is_active and row.state == "scheduled"
    assert "Call off the leaving" in client.get(person_url(teacher)).content.decode()
    client.post(person_url(teacher), {"action": "cancel_leaving", "leaving": str(row.pk)})
    row.refresh_from_db()
    assert row.state == "cancelled"
    assert client.post(person_url(teacher), {"action": "cancel_leaving", "leaving": "not-an-id"}).status_code == 404


def test_a_date_in_the_past_is_refused_on_the_form(client, people, make_user):
    teacher = make_user("teacher@test.example", "faculty")
    client.force_login(people["office"])
    yesterday = (timezone.localdate() - datetime.timedelta(days=1)).isoformat()
    assert client.post(person_url(teacher), {"action": "offboard", "reason": "Left", "leaving_on": yesterday}).status_code == 200
    teacher.refresh_from_db()
    assert teacher.is_active


def test_the_person_page_switches_an_offboarded_person_on_again(client, people, make_user):
    teacher = make_user("teacher@test.example", "faculty")
    lifecycle.offboard(teacher, people["office"], "Left")
    client.force_login(people["office"])
    assert client.post(person_url(teacher), {"action": "reactivate", "reason": ""}).status_code == 200
    assert client.post(person_url(teacher), {"action": "reactivate", "reason": "Back as a guest teacher"}).status_code == 302
    teacher.refresh_from_db()
    assert teacher.is_active


def test_a_refused_offboard_on_the_page_changes_nothing(client, people):
    client.force_login(people["office"])
    for target in ("dean", "admin", "office2"):
        assert client.post(person_url(people[target]), {"action": "offboard", "reason": "Test", "leaving_on": ""}).status_code == 403
        people[target].refresh_from_db()
        assert people[target].is_active
    html = client.get(person_url(people["dean"])).content.decode()
    assert 'value="offboard"' not in html  # no button for someone the viewer may not manage
    assert client.post(person_url(people["office"]), {"action": "offboard", "reason": "Me", "leaving_on": ""}).status_code == 403


def test_the_leavers_list_shows_scheduled_and_done_leavings_with_filters(client, people, make_user):
    done = make_user("done@test.example", "faculty", first_name="Dina")
    waiting = make_user("waiting@test.example", "faculty", first_name="Wanda")
    back = make_user("back@test.example", "faculty", first_name="Bela")
    called_off = make_user("calledoff@test.example", "faculty", first_name="Cora")
    lifecycle.offboard(done, people["office"], "Retired")
    lifecycle.offboard(waiting, people["office"], "Contract ends", tomorrow())
    lifecycle.offboard(back, people["office"], "Sabbatical")
    lifecycle.reactivate(back, people["office"], "Returned")
    lifecycle.cancel_scheduled(lifecycle.offboard(called_off, people["office"], "Resigned", tomorrow()), people["office"])
    url = reverse("core:settings_leavers")
    for viewer in (people["office"], people["dean"], people["admin"]):
        client.force_login(viewer)
        html = client.get(url).content.decode()
        assert all(name in html for name in ("done@test.example", "waiting@test.example", "back@test.example", "calledoff@test.example"))
    client.force_login(people["office"])
    scheduled = client.get(url, {"state": "scheduled"}).content.decode()
    assert "waiting@test.example" in scheduled and "done@test.example" not in scheduled and "calledoff@test.example" not in scheduled
    assert "done@test.example" in client.get(url, {"state": "done"}).content.decode()
    assert "back@test.example" in client.get(url, {"state": "reactivated"}).content.decode()
    assert "calledoff@test.example" in client.get(url, {"state": "cancelled"}).content.decode()
    searched = client.get(url, {"q": "Retired"}).content.decode()
    assert "done@test.example" in searched and "waiting@test.example" not in searched
    assert "done@test.example" not in client.get(url, {"source": "graduation"}).content.decode()


@pytest.mark.parametrize("who", ["student", "faculty", "website_editor", "programme_coordinator"])
def test_the_leavers_list_is_refused_to_everyone_outside_the_office_and_admin(client, make_user, who):
    person = coordinator(make_user) if who == "programme_coordinator" else make_user(f"{who}@test.example", who)
    client.force_login(person)
    assert client.get(reverse("core:settings_leavers")).status_code == 403


def test_the_leavers_page_is_in_the_office_and_admin_sidebars(people):
    from core.modules import registry

    for key, portal in (("office", "office"), ("dean", "office"), ("admin", "admin")):
        urls = [item.url() for _, items in registry.nav_for(people[key], portal) for item in items]
        assert reverse("core:settings_leavers") in urls
