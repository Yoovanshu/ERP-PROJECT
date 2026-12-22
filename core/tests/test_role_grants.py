"""Who may give and end which role (three tiers), that nobody touches their own roles, that a scope names a real object, and who is told.

The rule is docs/security/permission-matrix.md: office staff give ordinary roles; the Dean gives ordinary and sensitive roles; the
super admin gives everything; nobody gives or ends a role on their own account. Ending a role follows exactly the same rule.
"""
import datetime

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from core import events, roles, services
from core.models import AuditEvent, Notification, RoleAssignment
from core.roles import ORDINARY_ROLES, PRIVILEGED_ROLES, SENSITIVE_ROLES

ALL = sorted(ORDINARY_ROLES | SENSITIVE_ROLES | PRIVILEGED_ROLES)
SCOPED = {"programme_coordinator": ("programme", None)}  # filled with a real programme id inside the tests


@pytest.fixture
def staff(make_user):
    """One person for each kind of actor, and an ordinary person to give roles to."""
    return {
        "office": make_user("office@test.example", "office_staff", first_name="Neha"),
        "dean": make_user("dean@test.example", "dean", first_name="Dara"),
        "admin": make_user("admin@test.example", "super_admin", first_name="Asha"),
        "target": make_user("target@test.example", "faculty", first_name="Tara"),
    }


def give(target, role_key, structure, by):
    """Give a role the way Settings does, with a real programme for the one role that needs it."""
    scope = ("programme", structure["programme"].pk) if role_key == "programme_coordinator" else ("none", "")
    return services.assign_role(target, role_key, *scope, by=by)


def inbox(user):
    return list(Notification.objects.filter(user=user, kind="roles"))


# --- who may give what ---------------------------------------------------------------------------------

@pytest.mark.parametrize("role", ALL)
def test_office_staff_give_ordinary_roles_only(staff, role):
    assert services.can_grant(staff["office"], role, staff["target"]) is (role in ORDINARY_ROLES)


@pytest.mark.parametrize("role", ALL)
def test_the_dean_gives_ordinary_and_sensitive_roles_but_not_privileged_ones(staff, role):
    assert services.can_grant(staff["dean"], role, staff["target"]) is (role in ORDINARY_ROLES | SENSITIVE_ROLES)


@pytest.mark.parametrize("role", ALL)
def test_the_super_admin_gives_every_role(staff, role):
    assert services.can_grant(staff["admin"], role, staff["target"]) is True


@pytest.mark.parametrize("actor", ["office", "dean", "admin"])
@pytest.mark.parametrize("role", ALL)
def test_nobody_gives_or_ends_a_role_on_their_own_account(staff, actor, role):
    assert services.can_grant(staff[actor], role, staff[actor]) is False


@pytest.mark.parametrize("actor", ["office", "dean", "admin"])
def test_the_service_itself_refuses_a_self_grant_and_a_self_end(staff, actor, structure):
    person = staff[actor]
    with pytest.raises(PermissionDenied):
        services.assign_role(person, "faculty", by=person)
    own = person.role_assignments.first()
    with pytest.raises(PermissionDenied):
        services.end_role(own, by=person)
    own.refresh_from_db()
    assert own.valid_until is None


# --- the service enforces the tiers too, not only the Settings pages ------------------------------------

@pytest.mark.parametrize("role", sorted(SENSITIVE_ROLES | PRIVILEGED_ROLES))
def test_office_staff_cannot_give_a_sensitive_or_privileged_role_through_the_service(staff, structure, role):
    logged = AuditEvent.objects.count()
    with pytest.raises(PermissionDenied):
        give(staff["target"], role, structure, by=staff["office"])
    assert not staff["target"].role_assignments.filter(role_id=role).exists()
    assert AuditEvent.objects.count() == logged  # a refused grant writes nothing


@pytest.mark.parametrize("role", sorted(PRIVILEGED_ROLES))
def test_the_dean_cannot_give_a_privileged_role_through_the_service(staff, structure, role):
    with pytest.raises(PermissionDenied):
        give(staff["target"], role, structure, by=staff["dean"])
    assert not staff["target"].role_assignments.filter(role_id=role).exists()


@pytest.mark.parametrize("role", sorted(SENSITIVE_ROLES))
def test_the_dean_gives_a_sensitive_role_through_the_service(staff, structure, role):
    assert give(staff["target"], role, structure, by=staff["dean"]).role_id == role


def test_office_staff_give_an_ordinary_role_through_the_service(staff):
    assert services.assign_role(staff["target"], "class_rep", by=staff["office"]).role_id == "class_rep"


def test_nobody_without_a_giving_role_can_use_the_service(staff, make_user):
    teacher = make_user("teacher@test.example", "faculty")
    with pytest.raises(PermissionDenied):
        services.assign_role(staff["target"], "class_rep", by=teacher)


@pytest.mark.parametrize("role", sorted(SENSITIVE_ROLES | PRIVILEGED_ROLES))
def test_office_staff_cannot_end_a_sensitive_or_privileged_role_through_the_service(staff, structure, role):
    row = give(staff["target"], role, structure, by=staff["admin"])
    with pytest.raises(PermissionDenied):
        services.end_role(row, by=staff["office"])
    row.refresh_from_db()
    assert row.valid_until is None


@pytest.mark.parametrize("role", sorted(PRIVILEGED_ROLES))
def test_the_dean_cannot_end_a_privileged_role_through_the_service(staff, structure, role):
    row = give(staff["target"], role, structure, by=staff["admin"])
    with pytest.raises(PermissionDenied):
        services.end_role(row, by=staff["dean"])
    row.refresh_from_db()
    assert row.valid_until is None


def test_the_dean_ends_a_sensitive_role_through_the_service(staff, structure):
    row = give(staff["target"], "phd_coordinator", structure, by=staff["dean"])
    services.end_role(row, by=staff["dean"])
    row.refresh_from_db()
    assert row.valid_until is not None


@pytest.mark.parametrize("role", sorted(SENSITIVE_ROLES | PRIVILEGED_ROLES))
def test_the_system_grants_and_ends_any_role_with_no_person_named(staff, structure, role):
    """Seed data, data migrations and event handlers pass no `by`: they keep working, and are not checked against the tiers."""
    scope = ("programme", structure["programme"].pk) if role == "programme_coordinator" else ("none", "")
    row = services.assign_role(staff["target"], role, *scope)
    assert row.role_id == role and roles.holds(staff["target"], role)
    services.end_role(row)
    row.refresh_from_db()
    assert row.valid_until is not None


def test_a_body_membership_made_by_the_system_gives_the_office_bearer_role(student):
    from modules.bookings import services as bookings
    from modules.bookings.models import StudentBody

    body = StudentBody.objects.create(name="Finance Society", slug="finance-society")
    bookings.add_member(body, student, "convenor")  # no `by`: the system
    assert roles.holds(student.user, "office_bearer")
    bookings.end_membership(body.memberships.get(student=student))
    assert not roles.holds(student.user, "office_bearer")


def test_a_body_membership_made_by_office_staff_gives_the_role_and_by_a_student_is_refused(student, make_user):
    from modules.bookings import services as bookings
    from modules.bookings.models import StudentBody

    body = StudentBody.objects.create(name="Finance Society", slug="finance-society")
    office = make_user("office-bodies@test.example", "office_staff")
    other = make_user("other-student@test.example", "student")
    bookings.add_member(body, student, "president", by=office)
    assert roles.holds(student.user, "office_bearer")
    with pytest.raises(PermissionDenied):
        bookings.end_membership(body.memberships.get(student=student), by=other)
    assert roles.holds(student.user, "office_bearer")


def test_an_unknown_role_is_refused_and_so_is_someone_with_no_role(staff, make_user):
    nobody = make_user("nobody@test.example", "student")
    assert services.can_grant(staff["admin"], "invented_role", staff["target"]) is False
    assert services.can_grant(nobody, "faculty", staff["target"]) is False
    assert services.can_grant(None, "faculty", staff["target"]) is False


def test_a_django_superuser_counts_as_a_super_admin_and_nothing_more(staff, db):
    from core.models import User

    maintainer = User.objects.create_superuser(email="maint@test.example", password="x", first_name="Mina")
    assert services.can_grant(maintainer, "dean", staff["target"]) is True
    assert maintainer.role_keys == {"super_admin"}


def test_the_role_list_in_settings_holds_only_what_the_actor_may_give(staff):
    assert set(services.grantable_roles(staff["office"], staff["target"])) == set(ORDINARY_ROLES)
    assert set(services.grantable_roles(staff["dean"], staff["target"])) == set(ORDINARY_ROLES | SENSITIVE_ROLES)
    assert set(services.grantable_roles(staff["admin"], staff["target"])) == set(ALL)
    assert services.grantable_roles(staff["admin"], staff["admin"]) == []


@pytest.mark.parametrize(("actor", "role", "allowed"), [
    ("office", "grievance_committee", False), ("office", "faculty", True), ("dean", "grievance_committee", True),
    ("dean", "office_staff", False), ("admin", "office_staff", True), ("admin", "dean", True),
])
def test_ending_a_role_follows_exactly_the_rule_for_giving_it(client, staff, structure, actor, role, allowed):
    row = give(staff["target"], role, structure, by=staff["admin"])
    client.force_login(staff[actor])
    response = client.post(f"/portal/settings/roles/{row.pk}/end/")
    row.refresh_from_db()
    assert (response.status_code == 302) is allowed
    assert (row.valid_until is not None) is allowed


def test_person_page_add_role_refuses_a_role_the_actor_may_not_give(client, staff):
    client.force_login(staff["office"])
    response = client.post(f"/portal/settings/people/{staff['target'].pk}/", {"action": "add_role", "role": "dean", "scope_type": "none"})
    assert response.status_code == 200  # the form is shown again with an error: "dean" is not on the office staff's list
    assert not staff["target"].role_assignments.filter(role_id="dean").exists()


def test_a_crafted_post_cannot_add_a_role_to_your_own_account(client, staff):
    client.force_login(staff["admin"])
    client.post(f"/portal/settings/people/{staff['admin'].pk}/", {"action": "add_role", "role": "dean", "scope_type": "none"})
    assert not staff["admin"].role_assignments.filter(role_id="dean").exists()


def test_the_invite_page_refuses_to_give_a_role_to_your_own_email(client, staff):
    client.force_login(staff["office"])
    response = client.post("/portal/settings/people/invite/", {"email": staff["office"].email, "first_name": "Neha", "role": "faculty",
                                                               "scope_type": "none", "send_email": ""})
    assert response.status_code == 200
    assert not staff["office"].role_assignments.filter(role_id="faculty").exists()


def test_office_staff_invite_someone_with_an_ordinary_role_but_not_a_dean(client, staff):
    client.force_login(staff["office"])
    ok = client.post("/portal/settings/people/invite/", {"email": "new@test.example", "first_name": "New", "role": "faculty", "scope_type": "none"})
    assert ok.status_code == 302
    refused = client.post("/portal/settings/people/invite/", {"email": "new2@test.example", "first_name": "New", "role": "dean", "scope_type": "none"})
    assert refused.status_code == 200
    from core.models import User

    assert not User.objects.filter(email="new2@test.example").exists()


# --- a scoped role names a real object -----------------------------------------------------------------

def test_a_programme_coordinator_needs_a_programme_that_exists(staff, structure):
    for scope in [("none", ""), ("programme", ""), ("programme", "999999"), ("programme", "mba, i think"), ("batch", str(structure["batch"].pk))]:
        with pytest.raises(ValueError):
            services.assign_role(staff["target"], "programme_coordinator", *scope, by=staff["admin"])
    assert not staff["target"].role_assignments.filter(role_id="programme_coordinator").exists()
    row = services.assign_role(staff["target"], "programme_coordinator", "programme", structure["programme"].pk, by=staff["admin"])
    assert row.scope_id == str(structure["programme"].pk)


def test_any_scope_type_with_choices_refuses_an_id_that_is_not_on_the_list(staff, structure):
    with pytest.raises(ValueError):
        services.assign_role(staff["target"], "faculty_advisor", "batch", "424242", by=staff["admin"])
    row = services.assign_role(staff["target"], "faculty_advisor", "batch", structure["batch"].pk, by=staff["admin"])
    assert row.scope_type == "batch"


def test_the_forms_refuse_free_text_for_a_scope(client, staff, structure):
    client.force_login(staff["dean"])
    bad = {"action": "add_role", "role": "programme_coordinator", "scope_type": "programme", "scope_id": "not-a-programme"}
    response = client.post(f"/portal/settings/people/{staff['target'].pk}/", bad)
    assert response.status_code == 200 and b"not one of the choices" in response.content
    invite = client.post("/portal/settings/people/invite/", {"email": "pc@test.example", "first_name": "Pc", "role": "programme_coordinator",
                                                             "scope_type": "programme", "scope_id": "not-a-programme"})
    assert invite.status_code == 200
    from core.models import User

    assert not User.objects.filter(email="pc@test.example").exists()
    good = client.post(f"/portal/settings/people/{staff['target'].pk}/", {**bad, "scope_id": str(structure["programme"].pk)})
    assert good.status_code == 302
    assert staff["target"].role_assignments.filter(role_id="programme_coordinator", scope_id=str(structure["programme"].pk)).exists()


# --- the audit log, the event and the tell-tale messages -----------------------------------------------

def test_giving_and_ending_a_role_write_before_and_after_values_to_the_audit_log(staff, structure):
    row = give(staff["target"], "programme_coordinator", structure, by=staff["dean"])
    created = AuditEvent.objects.filter(object_type="core.RoleAssignment", object_id=str(row.pk), action="role_granted").get()
    assert created.changes["before"] is None and created.changes["after"]["role"] == "programme_coordinator"
    services.end_role(row, by=staff["dean"])
    ended = AuditEvent.objects.filter(object_type="core.RoleAssignment", object_id=str(row.pk), action="role_ended").get()
    assert ended.changes["before"]["valid_until"] is None and ended.changes["after"]["valid_until"]


def test_a_role_change_publishes_role_changed_after_the_commit(staff, django_capture_on_commit_callbacks):
    seen = []

    def record(user_id, role):
        seen.append((user_id, role))

    events.subscribe("role.changed")(record)
    try:
        with django_capture_on_commit_callbacks(execute=True):
            row = services.assign_role(staff["target"], "class_rep", by=staff["office"])
            services.end_role(row, by=staff["office"])
    finally:
        events._handlers["role.changed"].remove(record)
    assert seen == [(staff["target"].pk, "class_rep")] * 2


def test_the_dean_giving_a_sensitive_role_tells_the_person_and_the_super_admins_but_not_the_dean(staff, structure, make_user):
    second_admin = make_user("admin2@test.example", "super_admin", first_name="Ira")
    give(staff["target"], "programme_coordinator", structure, by=staff["dean"])
    mine = inbox(staff["target"])
    assert len(mine) == 1 and mine[0].title == "Role given: Programme coordinator"
    assert "You were given the role Programme coordinator (MBA (BA)) by Dara" in mine[0].body
    for admin in (staff["admin"], second_admin):
        told = inbox(admin)
        assert len(told) == 1
        today = timezone.localdate()
        assert told[0].body == (f"Tara was given the role Programme coordinator (MBA (BA)) by Dara on "
                                f"{today:%A}, {today.day} {today:%B %Y}.")
    assert inbox(staff["dean"]) == [] and inbox(staff["office"]) == []
    assert len(mail.outbox) == 3  # the person and both super admins, each with an email copy


def test_the_super_admin_giving_a_sensitive_role_tells_the_person_and_the_deans(staff, make_user):
    second_dean = make_user("dean2@test.example", "dean", first_name="Dev")
    services.assign_role(staff["target"], "grievance_committee", by=staff["admin"])
    assert len(inbox(staff["target"])) == 1
    assert len(inbox(staff["dean"])) == 1 and len(inbox(second_dean)) == 1
    assert inbox(staff["admin"]) == [] and inbox(staff["office"]) == []


def test_a_privileged_role_tells_the_person_every_dean_and_every_other_super_admin(staff, make_user):
    second_admin = make_user("admin2@test.example", "super_admin", first_name="Ira")
    services.assign_role(staff["target"], "office_staff", by=staff["admin"])
    for person in (staff["target"], staff["dean"], second_admin):
        assert len(inbox(person)) == 1
    assert inbox(staff["admin"]) == [] and inbox(staff["office"]) == []


def test_ending_a_sensitive_or_privileged_role_tells_the_same_people(staff, structure):
    row = give(staff["target"], "phd_coordinator", structure, by=staff["dean"])
    Notification.objects.all().delete()
    services.end_role(row, by=staff["dean"])
    name = row.role.name
    assert f"Your role {name} was ended by Dara" in inbox(staff["target"])[0].body
    assert f"The role {name} was ended for Tara by Dara" in inbox(staff["admin"])[0].body
    assert inbox(staff["dean"]) == []


def test_an_ordinary_role_and_a_server_command_tell_nobody(staff):
    services.assign_role(staff["target"], "class_rep", by=staff["office"])
    services.assign_role(staff["target"], "phd_coordinator")  # by=None: a seed or a command, in the audit log only
    assert Notification.objects.filter(kind="roles").count() == 0


def test_a_role_that_has_ended_is_told_nothing(staff, structure, make_user):
    old_dean = make_user("old-dean@test.example", "dean", first_name="Olu")
    future_admin = make_user("future-admin@test.example", first_name="Fay")
    RoleAssignment.objects.create(user=future_admin, role_id="super_admin", valid_from=timezone.localdate() + datetime.timedelta(days=3))
    services.end_role(old_dean.role_assignments.get(role_id="dean"), by=staff["admin"])
    Notification.objects.all().delete()
    give(staff["target"], "programme_coordinator", structure, by=staff["dean"])
    assert inbox(old_dean) == [] and inbox(future_admin) == []
    assert len(inbox(staff["admin"])) == 1


# --- the helper that answers "who holds this role now" -------------------------------------------------

def test_holders_honours_dates_scope_and_switched_off_accounts(staff, structure, make_user):
    today = timezone.localdate()
    ended = make_user("ended@test.example")
    RoleAssignment.objects.create(user=ended, role_id="dean", valid_until=today - datetime.timedelta(days=1))
    future = make_user("future@test.example")
    RoleAssignment.objects.create(user=future, role_id="dean", valid_from=today + datetime.timedelta(days=1))
    off = make_user("off@test.example", "dean")
    off.is_active = False
    off.save()
    assert roles.holders("dean") == [staff["dean"]]
    give(staff["target"], "programme_coordinator", structure, by=staff["admin"])
    other = make_user("other@test.example")
    services.assign_role(other, "programme_coordinator", "programme", structure["mcom"].pk, by=staff["admin"])
    assert roles.holders("programme_coordinator") == sorted([staff["target"], other], key=lambda u: u.first_name)
    assert roles.holders("programme_coordinator", "programme", structure["programme"].pk) == [staff["target"]]
    assert roles.holders("programme_coordinator", "batch") == []


def test_a_django_superuser_is_a_holder_of_super_admin(staff, db):
    from core.models import User

    maintainer = User.objects.create_superuser(email="maint@test.example", password="x", first_name="Mina")
    assert maintainer in roles.holders("super_admin") and staff["admin"] in roles.holders("super_admin")
    assert roles.holds(maintainer, "super_admin") and not roles.holds(maintainer, "dean")


def test_current_returns_only_the_valid_rows_of_that_role(staff):
    row = staff["target"].role_assignments.get(role_id="faculty")
    assert roles.current(staff["target"], "faculty") == [row]
    assert roles.current(staff["target"], "dean") == []
