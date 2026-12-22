"""The permission matrix, action by action: modules, approval chains, accounts and roles, the audit log, private files, /cms/ and /django-admin/.

Each test is named after the matrix row it checks. The right person succeeds, and each kind of wrong person is refused by the real service
or view. The tier rows (who gives which role) are read from the matrix document itself.
"""
import re

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import get_resolver, reverse

from core import accounts, audit, services
from core.models import ApprovalPolicy, ApprovalStep, AuditEvent, AuditLogError, ModuleFlag, Notification, RoleAssignment, User
from core.roles import ORDINARY_ROLES, PRIVILEGED_ROLES, SENSITIVE_ROLES
from core.security import AdminAreaMiddleware

from .matrix_files import private_files
from .matrix_world import cell_allows, matrix_row, sign_in
from .test_account_powers import FORBIDDEN, source_of, walk
from .test_matrix_actions_teaching import refused

ACTORS = {"O": "office", "D": "dean", "A": "admin"}


# --- modules and approval chains --------------------------------------------------------------------------------

def test_module_switches_are_written_by_the_super_admin_only(world, client):
    cast = world.cast
    for person in (cast.office, cast.dean, cast.instructor.user, cast.student.user, world.people["website_editor"].user):
        sign_in(client, person)
        assert client.post(reverse("core:settings_modules"), {"key": "fees"}).status_code == 403, person
    assert not ModuleFlag.objects.filter(key="fees", enabled=False).exists()
    sign_in(client, cast.admin)
    assert client.post(reverse("core:settings_modules"), {"key": "fees"}).status_code == 302  # no "enabled" box means off
    assert ModuleFlag.objects.get(key="fees").enabled is False
    event = AuditEvent.objects.filter(object_type="core.ModuleFlag").latest("at")
    assert event.changes["before"]["enabled"] is True and event.changes["after"]["enabled"] is False


def test_approval_chains_are_changed_by_the_dean_only_and_read_by_office_staff_and_the_super_admin(world, client):
    cast, policy = world.cast, ApprovalPolicy.objects.get(key="leave")
    step = {"order": 2, "label": "Dean", "role": "dean", "scope": "any"}
    for person in (cast.office, cast.admin, cast.coordinator, cast.instructor.user, cast.student.user):
        sign_in(client, person)
        assert client.post(reverse("core:settings_approval_policy", args=[policy.pk]), step).status_code == 403, person
    for person in (cast.office, cast.admin, cast.dean):
        sign_in(client, person)
        assert client.get(reverse("core:settings_approval_policy", args=[policy.pk])).status_code == 200, person
    assert policy.steps.count() == 1
    sign_in(client, cast.dean)
    assert client.post(reverse("core:settings_approval_policy", args=[policy.pk]), step).status_code == 302
    assert ApprovalStep.objects.filter(policy=policy, label="Dean").exists()
    assert Notification.objects.filter(user=cast.admin, title__startswith="Approval chain changed").exists()  # the super admin is told
    event = AuditEvent.objects.filter(object_type="core.ApprovalPolicy", object_id=str(policy.pk)).latest("at")
    assert len(event.changes["after"]) == len(event.changes["before"]) + 1


# --- accounts and roles -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("tier, row, group", [("ordinary", "Accounts: invite S, F, OB, FA", ORDINARY_ROLES),
                                              ("sensitive", "Accounts: grant sensitive roles", SENSITIVE_ROLES),
                                              ("privileged", "Accounts: grant privileged roles", PRIVILEGED_ROLES)])
def test_roles_are_given_by_the_tier_the_matrix_names_and_nobody_gives_their_own(world, tier, row, group):
    cells = matrix_row(row)
    target = world.make_user("target@test.example", "faculty", first_name="Tara")
    for column, key in ACTORS.items():
        actor = getattr(world.cast, key)
        for role in sorted(group):
            assert services.can_grant(actor, role, target) is cell_allows(cells[column]), f"{key} giving {role} ({tier})"
            assert services.can_grant(actor, role, actor) is False, f"{key} giving {role} to themselves"
    for key in ("student", "office_bearer", "faculty", "programme_coordinator", "website_editor", "ended_office_staff"):
        assert services.can_grant(world.people[key].user, "faculty", target) is False, key


def test_ending_a_role_follows_the_rule_for_giving_it_and_never_for_your_own_role(world, client):
    cast = world.cast
    target = world.make_user("target@test.example", "faculty", first_name="Tara")
    for role, allowed in (("faculty", {"office", "dean", "admin"}), ("website_editor", {"dean", "admin"}), ("office_staff", {"admin"})):
        for key in ("office", "dean", "admin"):
            row = services.assign_role(target, role, by=cast.admin)
            sign_in(client, getattr(cast, key))
            status = client.post(reverse("core:settings_end_role", args=[row.pk])).status_code
            row.refresh_from_db()
            assert (status == 302 and row.valid_until is not None) is (key in allowed), f"{key} ending {role}: {status}"
            assert status in (302, 403)
            RoleAssignment.objects.filter(pk=row.pk).update(valid_until=None)  # the same starting point for the next actor
    own = cast.office.role_assignments.get(role_id="office_staff")
    with pytest.raises(PermissionDenied):
        services.end_role(own, by=cast.office)  # nobody ends a role on their own account, even through the service


def test_office_staff_invite_ordinary_roles_the_dean_adds_sensitive_ones_and_neither_makes_a_dean(world, client):
    cast = world.cast
    sign_in(client, cast.office)
    invite = {"first_name": "New", "scope_type": "none"}
    assert client.post(reverse("core:settings_invite"), {**invite, "email": "new1@test.example", "role": "faculty"}).status_code == 302
    for role in ("website_editor", "dean"):
        assert client.post(reverse("core:settings_invite"), {**invite, "email": f"{role}@elsewhere.example", "role": role}).status_code == 200
        assert not User.objects.filter(email=f"{role}@elsewhere.example").exists()
    sign_in(client, cast.dean)
    assert client.post(reverse("core:settings_invite"), {**invite, "email": "new2@test.example", "role": "website_editor"}).status_code == 302
    assert client.post(reverse("core:settings_invite"), {**invite, "email": "boss@test.example", "role": "dean"}).status_code == 200
    assert User.objects.filter(email__in=["new1@test.example", "new2@test.example"]).count() == 2
    assert not User.objects.filter(email="boss@test.example").exists()


def test_accounts_are_switched_off_by_tier_and_never_for_yourself_or_the_last_super_admin(world):
    cast, people_ = world.cast, world.people
    ordinary, sensitive = cast.student.user, cast.coordinator
    assert accounts.switch_active(cast.office, ordinary) is False and accounts.switch_active(cast.office, ordinary) is True
    refused(lambda person: accounts.switch_active(person, ordinary), {"student": cast.student2.user, "teacher": cast.instructor.user, "coordinator": cast.coordinator})
    refused(lambda person: accounts.switch_active(cast.office, person), {"coordinator": sensitive, "office": people_["office_staff"].user, "dean": cast.dean, "admin": cast.admin})
    assert accounts.switch_active(cast.dean, sensitive) is False and accounts.switch_active(cast.dean, cast.office) is False
    refused(lambda person: accounts.switch_active(cast.dean, person), {"another dean": world.make_user("dean2@test.example", "dean"), "admin": cast.admin})
    for actor in (cast.office, cast.dean, cast.admin):
        with pytest.raises(PermissionDenied):
            accounts.switch_active(actor, actor)  # nobody switches off their own account
    assert accounts.last_admin_problem(cast.admin)  # the only active super admin
    second = world.make_user("admin2@test.example", "super_admin")
    assert accounts.switch_active(cast.admin, second) is False
    with pytest.raises(PermissionDenied):
        accounts.switch_active(second, second)


def test_nobody_sets_a_password_for_another_person_and_nobody_signs_in_as_someone_else():
    offenders = []
    for route, name, callback in walk(get_resolver().url_patterns):
        label = f"{route} {name} {callback.__module__} {getattr(callback, '__qualname__', '')}".lower()
        assert not any(word in label for word in FORBIDDEN), label  # no impersonation route
        if re.search(r"set_password\(|SetPasswordForm|AdminPasswordChangeForm", source_of(callback)) and not re.search(r"(^|:)(welcome|password_reset_confirm|wagtailadmin_password_reset_confirm)$", name):
            offenders.append((route, name))  # only the emailed-link views and the person's own page choose a password
    assert offenders == [], f"These views can set a password and are not emailed-link views: {offenders}"


# --- the audit log ----------------------------------------------------------------------------------------------

def test_nobody_changes_or_deletes_a_row_of_the_audit_log_and_the_tamper_check_still_passes(world):
    from core import audit_verify

    event = audit.log("update", summary="A change", changes={"before": {"a": 1}, "after": {"a": 2}}, actor=world.cast.office)
    event.summary = "rewritten"
    with pytest.raises(AuditLogError):
        event.save()
    with pytest.raises(AuditLogError):
        event.delete()
    with pytest.raises(AuditLogError):
        AuditEvent.objects.filter(pk=event.pk).update(summary="x")
    with pytest.raises(AuditLogError):
        AuditEvent.objects.all().delete()
    assert AuditEvent.objects.get(pk=event.pk).summary == "A change" and audit_verify.verify_chain().ok


def test_the_audit_log_is_read_by_office_staff_the_dean_and_the_super_admin_and_nobody_else(world, client):
    row = matrix_row("Audit log")
    url = reverse("core:settings_audit")
    for key, person in world.people.items():
        if person.user is None:
            assert client.get(url).status_code == 302
            continue
        sign_in(client, person.user)
        reads = any(cell_allows(row[column]) for column in person.columns)
        assert (client.get(url).status_code == 200) is reads, key
    before = AuditEvent.objects.count()
    sign_in(client, world.cast.admin)
    client.post(url, {"delete": "all", "action": "delete"})
    assert AuditEvent.objects.count() >= before  # the page only reads: a post deletes nothing


# --- private files, one kind at a time ---------------------------------------------------------------------------

def test_each_kind_of_private_file_opens_for_the_people_the_table_names_and_for_nobody_else(world, client):
    found = private_files(world)
    assert len(found) == 11
    for kind, (stored, allowed, denied) in found.items():
        owner_row_count = AuditEvent.objects.filter(object_type="core.StoredFile", object_id=str(stored.pk)).count()
        if stored.owner_id is not None:
            assert stored.can_view(world.cast.student.user), f"{kind}: the owner must open their own file"
        for person in allowed:
            person.clear_role_cache()
            assert stored.can_view(person), f"{kind}: {person} should open it"
        for person in denied:
            person.clear_role_cache()
            assert not stored.can_view(person), f"{kind}: {person} must not open it"
        sign_in(client, allowed[0])
        response = client.get(reverse("core:stored_file", args=[stored.pk]))
        assert response.status_code == 200, kind
        b"".join(response.streaming_content)
        assert AuditEvent.objects.filter(object_type="core.StoredFile", object_id=str(stored.pk)).count() == owner_row_count + 1, f"{kind}: the open is recorded"
        sign_in(client, denied[0])
        assert client.get(reverse("core:stored_file", args=[stored.pk])).status_code == 403, kind


def test_the_super_admin_opens_no_private_file_of_any_kind(world):
    for kind, (stored, _, _) in private_files(world).items():
        assert not stored.can_view(world.cast.admin), kind
        assert not stored.can_view(world.people["website_editor"].user), kind


# --- /cms/ and /django-admin/ ----------------------------------------------------------------------------------

def gate(user, path):
    """None when the admin-area gate lets the request through, else its response."""
    sentinel = HttpResponse("let through")
    request = RequestFactory().get(path)
    request.user = user
    request.session = {"two_step_ok": True}
    response = AdminAreaMiddleware(lambda r: sentinel)(request)
    return None if response is sentinel else response


def test_the_website_editor_opens_only_for_the_website_editor_and_the_super_admin(world):
    row = matrix_row("Website editor")
    for key, person in world.people.items():
        user = person.user or AnonymousUser()
        response = gate(user, "/cms/")
        wanted = any(cell_allows(row[column]) for column in person.columns)
        if person.user is None:
            assert response.status_code == 302 and "/accounts/login/" in response["Location"]
        else:
            assert (response is None) is wanted, f"{key}: /cms/ {'refused' if response else 'opened'}"
            if response is not None:
                assert response.status_code == 403


def test_the_django_admin_opens_only_for_a_superuser_and_never_for_a_role_alone(world, client):
    superuser = User.objects.create_superuser(email="maintainer@test.example", password="fcb-test-2026", first_name="Mina")
    for key, person in world.people.items():
        if person.user is None:
            continue
        sign_in(client, person.user)
        assert client.get("/django-admin/").status_code == 403, key  # the super admin role without the superuser flag too
    sign_in(client, superuser)
    assert client.get("/django-admin/").status_code == 200
    sign_in(client, None)
    assert client.get("/django-admin/").status_code == 302
