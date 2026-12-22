"""What the people who run accounts may do to someone else's account, and the things nobody may do at all.

Switching an account off or on, and sending the sign-in link again, follow one target rule (core/accounts.py). Nobody sets another
person's password, nobody signs in as someone else, and the demo one-click sign-in accepts only the ten persona cards.
"""
import inspect
import re
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.urls import URLPattern, URLResolver, get_resolver
from django.utils import timezone

from core import accounts, services
from core.demo import PERSONAS
from core.models import AuditEvent, RoleAssignment, User
from core.roles import ORDINARY_ROLES, PRIVILEGED_ROLES, SENSITIVE_ROLES

ROOT = Path(django_settings.BASE_DIR)


@pytest.fixture
def people(make_user):
    return {
        "office": make_user("office@test.example", "office_staff", first_name="Neha"),
        "dean": make_user("dean@test.example", "dean", first_name="Dara"),
        "admin": make_user("admin@test.example", "super_admin", first_name="Asha"),
        "admin2": make_user("admin2@test.example", "super_admin", first_name="Ira"),
        "dean2": make_user("dean2@test.example", "dean", first_name="Dev"),
        "office2": make_user("office2@test.example", "office_staff", first_name="Divya"),
    }


def person_with(make_user, role, n=0):
    return make_user(f"{role}{n}@holder.example", role)


# --- switching an account off or on --------------------------------------------------------------------

@pytest.mark.parametrize("role", sorted(ORDINARY_ROLES))
def test_office_staff_switch_off_and_on_accounts_with_only_ordinary_roles(people, make_user, role):
    target = person_with(make_user, role)
    assert accounts.switch_active(people["office"], target) is False
    target.refresh_from_db()
    assert target.is_active is False
    assert accounts.switch_active(people["office"], target) is True


@pytest.mark.parametrize("role", sorted(SENSITIVE_ROLES | PRIVILEGED_ROLES))
def test_office_staff_cannot_switch_an_account_with_a_sensitive_or_privileged_role(people, role):
    target = User.objects.create_user(email=f"{role}@holder.example", first_name="Holder")
    scope = ("programme", "1") if role == "programme_coordinator" else ("none", "")
    RoleAssignment.objects.create(user=target, role_id=role, scope_type=scope[0], scope_id=scope[1])
    with pytest.raises(PermissionDenied):
        accounts.switch_active(people["office"], target)
    target.refresh_from_db()
    assert target.is_active is True


@pytest.mark.parametrize(("target", "allowed"), [("office2", True), ("dean2", False), ("admin2", False)])
def test_the_dean_switches_office_staff_but_not_another_dean_or_a_super_admin(people, target, allowed):
    if allowed:
        assert accounts.switch_active(people["dean"], people[target]) is False
    else:
        with pytest.raises(PermissionDenied):
            accounts.switch_active(people["dean"], people[target])


def test_the_dean_switches_accounts_with_sensitive_roles(people, make_user):
    target = make_user("gc@holder.example", "grievance_committee")
    assert accounts.switch_active(people["dean"], target) is False


@pytest.mark.parametrize("target", ["office", "dean", "dean2", "admin2"])
def test_the_super_admin_switches_anyone_but_itself(people, target):
    assert accounts.switch_active(people["admin"], people[target]) is False
    people[target].refresh_from_db()
    assert people[target].is_active is False


@pytest.mark.parametrize("actor", ["office", "dean", "admin"])
def test_nobody_switches_off_their_own_account(people, actor):
    with pytest.raises(PermissionDenied):
        accounts.switch_active(people[actor], people[actor])
    assert accounts.can_manage(people[actor], people[actor])[0] is False


def test_the_last_active_super_admin_is_never_switched_off(people):
    people["admin2"].is_active = False
    people["admin2"].save()
    with pytest.raises(ValueError, match="last active super admin"):
        accounts.switch_active(people["admin2"], people["admin"])  # a stale session of a switched-off admin tries it
    people["admin"].refresh_from_db()
    assert people["admin"].is_active is True


def test_the_last_active_super_admin_keeps_the_role_too(people):
    row = people["admin"].role_assignments.get(role_id="super_admin")
    services.end_role(people["admin2"].role_assignments.get(role_id="super_admin"), by=people["admin"])  # another admin remains
    with pytest.raises(PermissionDenied):  # the Dean may not end this role at all (privileged tier)
        services.end_role(row, by=people["dean"])
    with pytest.raises(ValueError, match="last active super admin"):  # and a server command may not remove the last one
        services.end_role(row, by=None)
    row.refresh_from_db()
    assert row.valid_until is None


def test_switching_writes_before_and_after_to_the_audit_log(people, make_user):
    target = make_user("faculty@holder.example", "faculty")
    accounts.switch_active(people["office"], target)
    event = AuditEvent.objects.filter(object_type="core.User", object_id=str(target.pk), action="update").latest("at")
    assert event.actor == people["office"]
    assert event.changes == {"before": {"is_active": True}, "after": {"is_active": False}}


def test_the_person_page_shows_the_buttons_only_to_those_who_may_use_them(client, people, make_user):
    student = person_with(make_user, "student")
    client.force_login(people["office"])
    assert b"Switch off" in client.get(f"/portal/settings/people/{student.pk}/").content
    page = client.get(f"/portal/settings/people/{people['dean'].pk}/").content
    assert b"Switch off" not in page and b"Send sign-in link" not in page
    assert client.post(f"/portal/settings/people/{people['dean'].pk}/", {"action": "toggle_active"}).status_code == 403
    assert client.post(f"/portal/settings/people/{people['dean'].pk}/", {"action": "resend"}).status_code == 403
    assert client.post(f"/portal/settings/people/{student.pk}/", {"action": "toggle_active"}).status_code == 302
    student.refresh_from_db()
    assert student.is_active is False


JOINED_NOTE = "This person has already set up their account. They can use Forgot your password."


def test_the_send_link_button_is_there_only_for_an_account_that_has_not_joined(client, people, make_user):
    client.force_login(people["office"])
    waiting = newcomer_with("student")
    page = client.get(f"/portal/settings/people/{waiting.pk}/").content.decode()
    assert "Send sign-in link" in page and JOINED_NOTE not in page
    joined = person_with(make_user, "student")  # has a password
    page = client.get(f"/portal/settings/people/{joined.pk}/").content.decode()
    assert "Send sign-in link" not in page and JOINED_NOTE in page and "Switch off" in page


def test_an_account_that_signed_in_without_a_password_has_joined_too(client, people):
    client.force_login(people["office"])
    person = newcomer_with("student", "google@holder.example")
    User.objects.filter(pk=person.pk).update(last_login=timezone.now())  # signed in by Google or a passkey, never chose a password
    page = client.get(f"/portal/settings/people/{person.pk}/").content.decode()
    assert "Send sign-in link" not in page and JOINED_NOTE in page


def test_the_sign_in_link_card_stops_pointing_to_the_hidden_button(client, people, make_user):
    client.force_login(people["office"])
    waiting, joined = newcomer_with("student"), person_with(make_user, "student")
    assert "use the sign-in link button" in client.get(f"/portal/settings/people/{waiting.pk}/").content.decode()
    assert "use the sign-in link button" not in client.get(f"/portal/settings/people/{joined.pk}/").content.decode()


def test_nobody_who_has_joined_is_sent_a_link_by_a_hand_made_request(client, people, make_user, settings):
    settings.FCB = {**settings.FCB, "DEMO_MODE": True}
    client.force_login(people["office"])
    joined = person_with(make_user, "student")
    mail.outbox.clear()
    page = client.post(f"/portal/settings/people/{joined.pk}/", {"action": "resend"}, follow=True).content.decode()
    assert JOINED_NOTE in page and "Sign-in link sent" not in page and "Demo link" not in page
    assert mail.outbox == [] and User.objects.get(pk=joined.pk).invite_version == 0
    # a person the office may not manage is still refused outright, joined or not
    assert client.post(f"/portal/settings/people/{people['dean'].pk}/", {"action": "resend"}).status_code == 403


# --- the sign-in link ---------------------------------------------------------------------------------

@pytest.mark.parametrize(("actor", "target", "allowed"), [
    ("office", "office2", False), ("office", "dean", False), ("dean", "office2", True), ("dean", "dean2", False),
    ("dean", "admin", False), ("admin", "dean", True), ("admin", "admin2", True), ("admin", "admin", False), ("office", "office", False),
])
def test_resend_follows_the_same_target_rules(people, actor, target, allowed):
    assert accounts.can_manage(people[actor], people[target])[0] is allowed


def test_the_link_goes_only_to_the_accounts_own_email_and_is_not_returned_outside_demo_mode(people, make_user, settings):
    settings.FCB = {**settings.FCB, "DEMO_MODE": False}
    student = person_with(make_user, "student")
    assert accounts.resend_link(people["office"], student) is None
    assert [m.to for m in mail.outbox] == [[student.email]]
    assert student.email in mail.outbox[0].to and people["office"].email not in mail.outbox[0].to


def test_the_link_is_returned_for_the_screen_only_in_demo_mode(people, make_user, settings):
    settings.FCB = {**settings.FCB, "DEMO_MODE": True}
    link = accounts.resend_link(people["office"], person_with(make_user, "student"))
    assert link and "/accounts/welcome/" in link


def newcomer_with(role, email="newcomer@holder.example"):
    """An account made by the office that nobody has used yet: no password, never signed in."""
    user = User.objects.create_user(email=email, first_name="Newcomer")
    services.assign_role(user, role)
    return user


def test_no_link_is_shown_on_screen_outside_demo_mode(client, people, make_user, settings):
    settings.FCB = {**settings.FCB, "DEMO_MODE": False}
    student = newcomer_with("student")
    client.force_login(people["office"])
    page = client.post(f"/portal/settings/people/{student.pk}/", {"action": "resend"}, follow=True).content.decode()
    assert "/accounts/welcome/" not in page and "Demo link" not in page and "Sign-in link sent" in page
    invited = client.post("/portal/settings/people/invite/", {"email": "new@test.example", "first_name": "New", "role": "faculty",
                                                              "scope_type": "none", "send_email": "on"}, follow=True).content.decode()
    assert "/accounts/welcome/" not in invited


def test_in_demo_mode_the_link_is_shown_for_a_new_account_and_for_one_the_actor_may_manage_but_not_for_the_dean(client, people, make_user, settings):
    settings.FCB = {**settings.FCB, "DEMO_MODE": True}
    client.force_login(people["office"])
    new = client.post("/portal/settings/people/invite/", {"email": "new@test.example", "first_name": "New", "role": "faculty",
                                                          "scope_type": "none", "send_email": "on"})
    assert new.status_code == 200 and b"/accounts/welcome/" in new.content
    mail.outbox.clear()
    dean = client.post("/portal/settings/people/invite/", {"email": people["dean"].email, "first_name": "Dara", "role": "faculty",
                                                           "scope_type": "none", "send_email": "on"})
    assert dean.status_code == 302 and mail.outbox == []  # the Dean's account is not office staff's to send a link to


# --- nobody sets another person's password -------------------------------------------------------------

def walk(patterns, route="", namespaces=()):
    for item in patterns:
        if isinstance(item, URLResolver):
            yield from walk(item.url_patterns, route + str(item.pattern), namespaces + ((item.namespace,) if item.namespace else ()))
        elif isinstance(item, URLPattern):
            yield route + str(item.pattern), ":".join(namespaces + ((item.name,) if item.name else ())), item.callback


def source_of(callback):
    target = getattr(callback, "view_class", None) or inspect.unwrap(callback)
    try:
        return inspect.getsource(target)
    except (OSError, TypeError):
        return ""


# Views that choose a password from an emailed one-time link (the token proves the person owns the mailbox), and the person's own change.
TOKEN_VIEWS = re.compile(r"(^|:)(welcome|password_reset_confirm|wagtailadmin_password_reset_confirm)$")


def test_no_url_in_the_project_sets_the_password_of_another_person():
    offenders, seen = [], 0
    for route, name, callback in walk(get_resolver().url_patterns):
        seen += 1
        form = getattr(getattr(callback, "view_class", None), "form_class", None)
        is_set_form = bool(form) and issubclass(form, SetPasswordForm) and not issubclass(form, PasswordChangeForm)
        text = source_of(callback)
        sets = is_set_form or any(word in text for word in ("SetPasswordForm", "AdminPasswordChangeForm", "set_password(", "make_password("))
        if sets and not TOKEN_VIEWS.search(name):
            offenders.append((route, name))
    assert seen > 100
    assert offenders == [], f"These views can set a password and are not token views: {offenders}"


def test_the_django_admin_has_no_set_password_address():
    names = [name for _, name, _ in walk(get_resolver().url_patterns)]
    assert "admin:auth_user_password_change" not in names
    assert not [route for route, name, _ in walk(get_resolver().url_patterns) if re.search(r"/password/$", route) and name.startswith("admin:")]


def test_every_password_address_is_a_known_one():
    known = {"core:password_change", "core:password_reset", "core:password_reset_sent", "core:password_reset_confirm", "core:welcome",
             "admin:password_change", "admin:password_change_done"}
    found = {name for _, name, _ in walk(get_resolver().url_patterns) if "password" in name or "welcome" in name}
    assert {n for n in found if not n.startswith("wagtail")} <= known, "A new password address needs a decision: is it an emailed-token view?"


def test_no_project_code_sets_a_password_outside_account_creation_the_welcome_page_and_the_demo_seed():
    # scripts/dev/browser_lib/checks_privacy.py gives a fictional student a password in the THROWAWAY COPY of the demo data that scripts/dev/browser_check.py makes; it never runs on real data
    allowed = {"core/models.py", "core/views.py", "core/seed.py", "scripts/dev/browser_lib/checks_privacy.py"}
    found = set()
    for path in ROOT.rglob("*.py"):
        parts = path.relative_to(ROOT).parts
        if parts[0] in {"archive", ".venv", "docs", "node_modules"} or "tests" in parts or "migrations" in parts or path.name == "conftest.py":
            continue
        text = path.read_text(encoding="utf-8")
        if re.search(r"\bset_password\(|SetPasswordForm|AdminPasswordChangeForm", text):
            found.add("/".join(parts))
    assert found <= allowed, f"Password setting found in: {sorted(found - allowed)}"


def test_no_management_command_sets_a_password():
    for path in (ROOT / "core" / "management" / "commands").glob("*.py"):
        assert "set_password" not in path.read_text(encoding="utf-8"), path.name


# --- nobody signs in as someone else -------------------------------------------------------------------

FORBIDDEN = ("impersonat", "login_as", "loginas", "hijack")


def test_there_is_no_way_to_sign_in_as_someone_else():
    for route, name, callback in walk(get_resolver().url_patterns):
        label = f"{route} {name} {callback.__module__} {getattr(callback, '__qualname__', '')} {getattr(getattr(callback, 'view_class', None), '__qualname__', '')}".lower()
        assert not any(word in label for word in FORBIDDEN), label
        assert not re.search(r"(^|/)su/", route), route
    installed = " ".join(django_settings.INSTALLED_APPS + django_settings.MIDDLEWARE).lower()
    assert not any(word in installed for word in FORBIDDEN)


# --- the demo one-click sign-in ------------------------------------------------------------------------

@pytest.fixture
def demo(settings):
    settings.FCB = {**settings.FCB, "DEMO_MODE": True}


@pytest.mark.parametrize("email", ["dean-office@fcb.example", "someone@fcb.example", "student@students.fcb.example", "real@test.example", ""])
def test_demo_sign_in_accepts_only_the_exact_persona_addresses(client, make_user, demo, email):
    make_user(email or "x@test.example", "dean")
    response = client.post("/accounts/demo-login/", {"email": email})
    assert response.status_code == 403
    assert "_auth_user_id" not in client.session


def test_the_dean_office_account_that_exists_is_still_refused(client, make_user, demo):
    make_user("dean-office@fcb.example", "dean")
    assert client.post("/accounts/demo-login/", {"email": "dean-office@fcb.example"}).status_code == 403
    assert "_auth_user_id" not in client.session


@pytest.mark.parametrize("persona", [p["email"] for p in PERSONAS])
def test_every_persona_card_still_signs_in_and_is_recorded_as_a_demo_sign_in(client, make_user, demo, persona):
    user = make_user(persona, "student")
    assert client.post("/accounts/demo-login/", {"email": persona}).status_code == 302
    assert client.session["_auth_user_id"] == str(user.pk)
    event = AuditEvent.objects.filter(action="demo_login", actor=user).latest("at")
    assert event.summary.startswith("Demo sign-in") and event.changes["demo"] is True


def test_demo_sign_in_does_nothing_when_demo_mode_is_off(client, make_user, settings):
    settings.FCB = {**settings.FCB, "DEMO_MODE": False}
    make_user("student@fcb.example", "student")
    assert client.post("/accounts/demo-login/", {"email": "student@fcb.example"}).status_code == 404
    assert "_auth_user_id" not in client.session


def test_a_normal_sign_in_is_not_marked_as_a_demo_one(client, make_user):
    user = make_user("pat@test.example", "student")
    client.post("/accounts/login/", {"username": "pat@test.example", "password": "fcb-test-2026"})
    event = AuditEvent.objects.filter(action="login", actor=user).latest("at")
    assert "demo" not in event.changes and not event.summary.startswith("Demo")
