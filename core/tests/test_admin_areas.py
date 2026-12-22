"""The two admin areas: /django-admin/ (the maintainer) and /cms/ (website editors), and what the Django admin may and may not do."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import NoReverseMatch, reverse

from core.admin import EditAccountForm, NewAccountForm, RoleAssignmentInline, UserAdmin
from core.models import ApprovalAction, Notification, StoredFile, User
from core.security import AdminAreaMiddleware, address_allowed
from core.tests.helpers import PRODUCTION_ENV

LOGIN = "/accounts/login/"
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def editor(make_user):
    return make_user("editor@test.example", "website_editor")


@pytest.fixture
def maintainer(db):
    return User.objects.create_superuser(email="maintainer@test.example", password="fcb-test-2026", first_name="Mina")


def gate(user, path, **extra):
    """What the admin-area gate does with this person and path: the response, or None when the request was let through."""
    sentinel = HttpResponse("let through")
    request = RequestFactory().get(path, **extra)
    request.user = user
    request.session = {"two_step_ok": True}
    response = AdminAreaMiddleware(lambda r: sentinel)(request)
    return None if response is sentinel else response


# --- who may open what -----------------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/cms/", "/cms/pages/", "/django-admin/", "/django-admin/core/user/", "/cms", "/django-admin"])
def test_someone_not_signed_in_is_sent_to_the_sites_sign_in(client, db, path):
    response = client.get(path)
    assert response.status_code == 302 and response["Location"].startswith(LOGIN + "?next=" + path)


@pytest.mark.parametrize("path", ["/cms/", "/django-admin/"])
def test_students_faculty_and_office_staff_are_refused_in_both_areas(client, student, faculty, office, path):
    for person in (student.user, faculty.user, office):
        client.force_login(person)
        response = client.get(path)
        assert response.status_code == 403
        assert b"You do not have access to this page" in response.content


def test_a_website_editor_may_open_the_editor_but_not_the_django_admin(client, editor):
    assert gate(editor, "/cms/") is None
    assert gate(editor, "/cms/pages/3/edit/") is None
    client.force_login(editor)
    assert client.get("/django-admin/").status_code == 403


def test_a_superuser_may_open_both(client, maintainer):
    assert gate(maintainer, "/cms/") is None
    client.force_login(maintainer)
    assert client.get("/django-admin/").status_code == 200


def test_a_super_admin_role_without_the_superuser_flag_opens_the_editor_but_not_the_django_admin(make_user):
    person = make_user("role-only@test.example", "super_admin")
    assert gate(person, "/cms/") is None
    assert gate(person, "/django-admin/").status_code == 403


def test_other_pages_are_never_touched_by_the_gate(student):
    assert gate(student.user, "/portal/") is None
    assert gate(student.user, "/cms-news/") is None  # only /cms and /cms/... count
    assert gate(AnonymousUser(), "/") is None


# --- the on and off switch, the address list, two-step -------------------------------------------------------

def test_the_django_admin_answers_page_not_found_when_it_is_switched_off(client, maintainer, settings):
    settings.DJANGO_ADMIN_ENABLED = False
    client.force_login(maintainer)
    assert client.get("/django-admin/").status_code == 404
    assert client.get("/django-admin/core/user/").status_code == 404
    assert client.get("/django-admin/login/").status_code == 404
    assert gate(maintainer, "/cms/") is None  # the page editor is unaffected


def production_settings(**env):
    """Read config/settings/prod.py in a separate Python, so its changes to shared settings never leak into other tests."""
    code = "import config.settings.prod as p; print(p.DJANGO_ADMIN_ENABLED, p.ADMIN_REQUIRE_TWO_STEP, p.X_FRAME_OPTIONS, p.SECURE_HSTS_SECONDS, p.SECURE_HSTS_INCLUDE_SUBDOMAINS, p.SECURE_HSTS_PRELOAD)"
    clean = {key: value for key, value in os.environ.items() if key not in ("DJANGO_ADMIN_ENABLED", "ADMIN_REQUIRE_TWO_STEP", "HSTS_INCLUDE_SUBDOMAINS")}
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env={**clean, "SECRET_KEY": "k" * 64, **PRODUCTION_ENV, **env}, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return result.stdout.split()


def test_production_switches_the_django_admin_off_and_asks_for_two_step_unless_told_otherwise():
    assert production_settings() == ["False", "True", "DENY", "31536000", "True", "False"]


def test_production_can_switch_the_django_admin_on_and_two_step_off_from_the_environment():
    settings_read = production_settings(DJANGO_ADMIN_ENABLED="1", ADMIN_REQUIRE_TWO_STEP="0", HSTS_INCLUDE_SUBDOMAINS="0")
    assert settings_read[:2] == ["True", "False"] and settings_read[4] == "False"


def test_two_step_is_required_when_the_setting_is_on(client, maintainer, settings):
    settings.ADMIN_REQUIRE_TWO_STEP = True
    client.force_login(maintainer)
    for path in ("/django-admin/", "/cms/"):
        response = client.get(path)
        assert response.status_code == 302 and response["Location"] == reverse("core:two_step_setup")


def test_two_step_set_up_but_not_confirmed_in_this_session_goes_to_the_code_page(client, maintainer, settings):
    settings.ADMIN_REQUIRE_TWO_STEP = True
    maintainer.two_step_enabled, maintainer.two_step_secret = True, "JBSWY3DPEHPK3PXP"
    maintainer.save()
    client.force_login(maintainer)
    response = client.get("/django-admin/")
    assert response.status_code == 302 and response["Location"].startswith(reverse("core:two_step_verify") + "?next=")
    session = client.session
    session["two_step_ok"] = True
    session.save()
    assert client.get("/django-admin/").status_code == 200


def test_two_step_is_not_asked_for_when_the_setting_is_off(client, maintainer, settings):
    settings.ADMIN_REQUIRE_TWO_STEP = False
    client.force_login(maintainer)
    assert client.get("/django-admin/").status_code == 200


def test_the_address_list_answers_page_not_found_to_everyone_else_even_a_superuser(client, maintainer, settings):
    settings.ADMIN_ALLOWED_NETWORKS = ["10.0.0.0/8", "2001:db8::/32"]
    client.force_login(maintainer)
    assert client.get("/django-admin/", REMOTE_ADDR="192.0.2.9").status_code == 404
    assert client.get("/cms/", REMOTE_ADDR="192.0.2.9").status_code == 404
    assert client.get("/django-admin/", REMOTE_ADDR="10.20.30.40").status_code == 200
    assert client.get("/django-admin/", REMOTE_ADDR="2001:db8::5").status_code == 200
    client.logout()
    assert client.get("/django-admin/", REMOTE_ADDR="192.0.2.9").status_code == 404  # not even the sign-in redirect gives it away


def test_the_address_list_reads_networks_and_single_addresses_and_refuses_what_it_cannot_read(settings):
    settings.ADMIN_ALLOWED_NETWORKS = ["203.0.113.7/32", "192.168.1.0/24"]
    allowed = lambda ip: address_allowed(RequestFactory().get("/", REMOTE_ADDR=ip))  # noqa: E731
    assert allowed("203.0.113.7") and allowed("192.168.1.200") and allowed("::ffff:192.168.1.5")
    assert not allowed("203.0.113.8") and not allowed("192.168.2.1") and not allowed("not an address") and not allowed("")


def test_no_list_means_no_limit(settings):
    settings.ADMIN_ALLOWED_NETWORKS = []
    assert address_allowed(RequestFactory().get("/", REMOTE_ADDR="198.51.100.1"))


# --- the page editor must not be a second way to manage accounts ---------------------------------------------

def test_even_a_superuser_cannot_list_add_or_edit_accounts_in_the_page_editor(client, maintainer, student):
    client.force_login(maintainer)
    for path in ("/cms/users/", "/cms/users/new/"):
        response = client.get(path)
        assert response.status_code == 302 and response["Location"] == "/cms/"  # Wagtail's own "no permission" answer
    sent = {"email": "sneaky@test.example", "first_name": "Sneaky", "password1": "abcdefghij1!", "password2": "abcdefghij1!"}
    assert client.post("/cms/users/new/", sent).status_code == 302
    assert not User.objects.filter(email="sneaky@test.example").exists()
    assert client.get(f"/cms/users/edit/{student.user.pk}/").status_code == 302


def test_the_page_editor_has_no_password_screens_of_its_own(client, maintainer):
    client.force_login(maintainer)
    assert client.get("/cms/password_change/").status_code == 404
    assert client.get("/cms/password_reset/").status_code == 404


def test_the_page_editor_does_not_send_email_hashes_to_gravatar(settings):
    assert settings.WAGTAIL_GRAVATAR_PROVIDER_URL is None


# --- what the Django admin can and cannot do -------------------------------------------------------------

def test_the_sign_in_page_of_the_django_admin_is_the_sites_own(maintainer, student):
    request = RequestFactory().get("/django-admin/login/", {"next": "/django-admin/core/user/"})
    request.user = AnonymousUser()
    response = admin.site.login(request)
    assert response.status_code == 302 and response["Location"] == LOGIN + "?next=/django-admin/core/user/"
    request.user = student.user  # signed in but not allowed: refuse, never bounce between the two pages
    with pytest.raises(PermissionDenied):
        admin.site.login(request)


def test_there_is_no_way_to_set_another_persons_password_in_the_django_admin(client, maintainer, student):
    with pytest.raises(NoReverseMatch):
        reverse("admin:auth_user_password_change", args=[student.user.pk])
    client.force_login(maintainer)
    page = client.get(f"/django-admin/core/user/{student.user.pk}/password/", follow=True)
    assert b"Enter a new password" not in page.content and b"password1" not in page.content
    change = client.get(reverse("admin:core_user_change", args=[student.user.pk]))
    assert change.status_code == 200 and b"/password/" not in change.content and b"algorithm" not in change.content.lower()
    assert "password" not in EditAccountForm().fields and "password1" not in NewAccountForm().fields


def test_the_maintainers_own_password_is_changed_on_the_sites_own_page(client, maintainer):
    client.force_login(maintainer)
    response = client.get(reverse("admin:password_change"))
    assert response.status_code == 302 and response["Location"] == reverse("core:password_change")


def test_the_page_editors_account_page_cannot_change_the_sign_in_email(client, maintainer, settings):
    """Wagtail's own account page (/cms/account/) let a super user type a new email, with no audit row and no approval: an account takeover
    by password reset. The email field is switched off (WAGTAIL_EMAIL_MANAGEMENT_ENABLED), so a post that names one changes nothing."""
    assert settings.WAGTAIL_EMAIL_MANAGEMENT_ENABLED is False
    client.force_login(maintainer)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    page = client.get("/cms/account/")
    assert page.status_code == 200 and b"name_email-email" not in page.content
    before = User.objects.get(pk=maintainer.pk).email
    client.post("/cms/account/", {"name_email-first_name": "Mina", "name_email-last_name": "X", "name_email-email": "attacker@evil.example",
                                  "locale-preferred_language": "en", "theme-theme": "system", "theme-density": "default",
                                  "theme-contrast": "system", "theme-keyboard_shortcuts": "on"})
    assert User.objects.get(pk=maintainer.pk).email == before == "maintainer@test.example"


def test_what_decides_access_is_read_only_and_the_two_step_secret_is_never_shown(client, maintainer, student):
    model_admin = admin.site._registry[User]
    assert isinstance(model_admin, UserAdmin)
    existing = set(model_admin.get_readonly_fields(None, student.user))
    assert {"is_superuser", "is_staff", "groups", "user_permissions", "two_step_enabled", "email"} <= existing
    shown = {name for _, options in model_admin.get_fieldsets(None, student.user) for name in options["fields"]}
    assert "two_step_secret" not in shown and "password" not in shown
    client.force_login(maintainer)
    student.user.two_step_secret = "SECRETSECRETSECRE"
    student.user.save()
    assert b"SECRETSECRETSECRE" not in client.get(reverse("admin:core_user_change", args=[student.user.pk])).content


def test_a_post_cannot_turn_someone_into_a_superuser(client, maintainer, student):
    client.force_login(maintainer)
    url = reverse("admin:core_user_change", args=[student.user.pk])
    client.post(url, {"first_name": "Asha", "last_name": "Rao", "phone": "", "is_active": "on", "is_superuser": "on", "is_staff": "on"})
    student.user.refresh_from_db()
    assert not student.user.is_superuser and not student.user.is_staff


def test_roles_are_shown_but_cannot_be_changed_in_the_django_admin(rf, maintainer):
    inline = RoleAssignmentInline(User, admin.site)
    request = rf.get("/")
    request.user = maintainer
    assert not inline.has_add_permission(request) and not inline.has_change_permission(request) and not inline.has_delete_permission(request)
    assert set(inline.readonly_fields) == set(inline.fields)


def test_a_new_account_is_made_with_email_and_name_and_the_person_chooses_the_password(client, maintainer, roles):
    client.force_login(maintainer)
    response = client.post(reverse("admin:core_user_add"), {"email": "New.Person@Test.Example", "first_name": "Nia", "last_name": "Das"})
    assert response.status_code == 302
    person = User.objects.get(email="new.person@test.example")
    assert not person.has_usable_password()
    assert len(mail.outbox) == 1 and "choose your password" in mail.outbox[0].body and mail.outbox[0].to == [person.email]
    assert re.search(r"/accounts/welcome/", mail.outbox[0].body)


def test_an_account_cannot_be_deleted_in_the_django_admin(rf, maintainer, student):
    request = rf.get("/")
    request.user = maintainer
    assert not admin.site._registry[User].has_delete_permission(request, student.user)


def test_private_content_is_not_in_the_django_admin_at_all_and_decisions_are_read_only(rf, maintainer):
    assert not admin.site.is_registered(StoredFile)
    assert not admin.site.is_registered(Notification)
    request = rf.get("/")
    request.user = maintainer
    decisions = admin.site._registry[ApprovalAction]
    assert not decisions.has_add_permission(request) and not decisions.has_change_permission(request) and not decisions.has_delete_permission(request)
