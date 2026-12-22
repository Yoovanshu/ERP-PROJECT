"""The super admin is a platform admin with its own portal: Settings, modules, approval chains (read), the audit log and the website
editor. It does not open the office portal or any module's office pages. Office staff and the Dean keep the Settings pages they need.
"""
import pytest
from django.core import mail

from core import approvals
from core.models import ApprovalPolicy, ApprovalStep, AuditEvent, ModuleFlag, Notification, StoredFile, User
from core.modules import registry
from core.permissions import default_portal, is_office, is_platform_admin, portals_for
from core.seed import seed_policies

SETTINGS_PAGES = ["/portal/settings/", "/portal/settings/people/", "/portal/settings/approvals/", "/portal/settings/audit/"]
OWN_PAGES = ("/portal/settings/", "/portal/notifications/", "/portal/account/", "/portal/my-data/")  # pages the admin portal shares with the office portal


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin", first_name="Asha")


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dara")


@pytest.fixture
def clerk(make_user):
    return make_user("clerk@test.example", "office_staff", first_name="Neha")


def nav_urls(user, portal):
    """Every address in this person's sidebar for one portal."""
    return [item.url() for _, items in registry.nav_for(user, portal) for item in items]


def sign_in(client, user, portal=None):
    client.force_login(user)
    if portal:
        session = client.session
        session["portal"] = portal
        session.save()


# --- the portal itself -----------------------------------------------------------------------------------

def test_the_super_admin_has_only_the_admin_portal_and_lands_on_it(client, admin):
    assert portals_for(admin) == ["admin"]
    assert default_portal(admin) == "admin"
    assert is_platform_admin(admin) and not is_office(admin)
    client.force_login(admin)
    assert client.get("/portal/")["Location"] == "/portal/admin/"


def test_the_admin_home_shows_the_five_cards_drawn_from_the_registry(client, admin):
    client.force_login(admin)
    page = client.get("/portal/admin/")
    assert page.status_code == 200
    html = page.content.decode()
    for title in ["People and roles", "Modules", "Approval chains", "Audit log", "Website editor"]:
        assert title in html
    assert 'href="/cms/"' in html
    cards = [widget for widget, _ in registry.widgets_for(page.wsgi_request, "admin")]
    assert len(cards) == 5


def test_the_admin_can_open_every_settings_page_and_modules(client, admin):
    client.force_login(admin)
    for url in SETTINGS_PAGES + ["/portal/settings/modules/"]:
        assert client.get(url).status_code == 200, url


def test_every_page_in_the_admin_sidebar_opens(client, admin):
    client.force_login(admin)
    urls = nav_urls(admin, "admin")
    assert {"/portal/admin/", "/portal/settings/people/", "/portal/settings/modules/", "/portal/settings/approvals/", "/portal/settings/audit/"} <= set(urls)
    for url in urls:
        assert client.get(url).status_code == 200, url


def test_the_admin_sidebar_has_no_office_module_page(admin):
    assert all(url.startswith(("/portal/admin/", "/portal/settings/", "/portal/notifications/", "/portal/account/", "/portal/my-data/")) for url in nav_urls(admin, "admin"))


def test_the_portal_switcher_shows_admin_to_people_who_have_it(client, make_user):
    both = make_user("both@test.example", "faculty", "super_admin")
    assert portals_for(both) == ["faculty", "admin"]
    assert default_portal(both) == "faculty"
    client.force_login(both)
    html = client.get("/portal/faculty/").content.decode()
    assert "/portal/switch/admin/" in html and ">Admin<" in html
    assert client.get("/portal/switch/admin/")["Location"] == "/portal/admin/"
    assert client.get("/portal/admin/").status_code == 200


def test_the_default_portal_order_is_office_faculty_student_admin(make_user):
    assert default_portal(make_user("a@test.example", "student", "super_admin")) == "student"
    assert default_portal(make_user("b@test.example", "faculty", "student", "super_admin")) == "faculty"
    assert default_portal(make_user("c@test.example", "office_staff", "faculty", "super_admin")) == "office"


def test_a_django_superuser_counts_as_the_platform_admin_and_nothing_more(client, db):
    maintainer = User.objects.create_superuser(email="maint@test.example", password="x", first_name="Mina")
    assert is_platform_admin(maintainer) and not is_office(maintainer)
    client.force_login(maintainer)
    assert client.get("/portal/admin/").status_code == 200
    assert client.get("/portal/office/").status_code == 403


def test_office_staff_and_the_dean_cannot_open_the_admin_portal(client, clerk, dean):
    for person in (clerk, dean):
        client.force_login(person)
        assert client.get("/portal/admin/").status_code == 403
        assert client.get("/portal/switch/admin/").status_code == 403


# --- the super admin stays out of the office --------------------------------------------------------------

def test_the_super_admin_cannot_open_the_office_portal_or_switch_to_it(client, admin):
    client.force_login(admin)
    assert client.get("/portal/office/").status_code == 403
    assert client.get("/portal/switch/office/").status_code == 403


def test_the_super_admin_gets_403_on_every_office_module_page(client, admin, clerk):
    """The list is the office sidebar as an office user sees it, so a new module's pages are covered by themselves."""
    pages = [url for url in nav_urls(clerk, "office") if not url.startswith(OWN_PAGES)]
    assert len(pages) > 20
    client.force_login(admin)
    allowed = [url for url in pages if client.get(url).status_code != 403]
    assert allowed == [], f"The super admin can open: {allowed}"


def test_the_super_admin_cannot_read_a_file_it_does_not_own(admin, clerk):
    stored = StoredFile.objects.create(file="x.pdf", original_name="Receipt.pdf", mime="application/pdf", owner=clerk)
    assert stored.can_view(admin) is False


def test_the_sidebar_of_office_staff_and_the_dean_matches_what_the_settings_views_allow(client, clerk, dean):
    for person in (clerk, dean):
        client.force_login(person)
        urls = nav_urls(person, "office")
        assert "/portal/settings/modules/" not in urls
        assert "/portal/settings/people/" in urls and "/portal/settings/approvals/" in urls and "/portal/settings/audit/" in urls
        for url in [u for u in urls if u.startswith("/portal/settings/")]:
            assert client.get(url).status_code == 200, url
        assert client.get("/portal/settings/modules/").status_code == 403


def test_the_edit_the_website_link_follows_the_role_not_is_staff(client, make_user, admin):
    plain_staff = make_user("staff@test.example", "faculty")
    plain_staff.is_staff = True
    plain_staff.save()
    editor = make_user("editor@test.example", "faculty", "website_editor")
    client.force_login(plain_staff)
    assert 'href="/cms/"' not in client.get("/portal/faculty/").content.decode()
    client.force_login(editor)
    assert 'href="/cms/"' in client.get("/portal/faculty/").content.decode()
    client.force_login(admin)
    assert 'href="/cms/"' in client.get("/portal/admin/").content.decode()


def test_two_step_sign_in_is_still_required_for_the_super_admin(client, admin, settings):
    settings.FCB = {**settings.FCB, "REQUIRE_TWO_STEP_FOR_STAFF": True}
    client.force_login(admin)
    assert client.get("/portal/admin/")["Location"] == "/accounts/two-step/setup/"


# --- modules: the super admin only ---------------------------------------------------------------------

def test_only_the_super_admin_switches_modules(client, admin, clerk, dean):
    for person in (clerk, dean):
        client.force_login(person)
        assert client.post("/portal/settings/modules/", {"key": "fees", "enabled": ""}).status_code == 403
    assert not ModuleFlag.objects.exists()
    client.force_login(admin)
    assert client.post("/portal/settings/modules/", {"key": "fees", "enabled": ""}).status_code == 302
    assert ModuleFlag.objects.get(key="fees").enabled is False
    event = AuditEvent.objects.filter(object_type="core.ModuleFlag", object_id="fees").latest("at")
    assert event.changes == {"before": {"enabled": True}, "after": {"enabled": False}}


# --- approval chains: read for office and admin, written by the Dean only --------------------------------

@pytest.fixture
def chain(db, roles):
    seed_policies()
    return ApprovalPolicy.objects.get(key="faculty-booking")


def add_step(client, chain, label="Library check"):
    return client.post(f"/portal/settings/approvals/{chain.pk}/", {"order": 2, "label": label, "role": "dean", "scope": "any"})


def test_office_staff_the_dean_and_the_super_admin_all_read_the_chains(client, chain, admin, clerk, dean):
    for person in (admin, clerk, dean):
        client.force_login(person)
        assert client.get("/portal/settings/approvals/").status_code == 200
        assert client.get(f"/portal/settings/approvals/{chain.pk}/").status_code == 200


def test_only_the_dean_changes_a_chain(client, chain, admin, clerk, dean):
    for person in (clerk, admin):
        client.force_login(person)
        assert add_step(client, chain).status_code == 403
        assert b"Add a step" not in client.get(f"/portal/settings/approvals/{chain.pk}/").content
    assert chain.steps.count() == 1
    client.force_login(dean)
    assert add_step(client, chain).status_code == 302
    assert chain.steps.count() == 2


def test_the_dean_changing_a_chain_is_audited_with_before_and_after_and_the_super_admins_are_told(client, chain, admin, dean, clerk):
    client.force_login(dean)
    add_step(client, chain)
    event = AuditEvent.objects.filter(object_type="core.ApprovalPolicy", object_id=str(chain.pk)).latest("at")
    assert event.changes["before"] == ["1. Department office (Office staff, Anyone with the role)"]
    assert event.changes["after"][1] == "2. Library check (Dean, Anyone with the role)"
    told = Notification.objects.filter(user=admin)
    assert told.count() == 1 and "Dara changed the approval chain" in told[0].body
    assert not Notification.objects.filter(user__in=[dean, clerk]).exists()
    assert any(admin.email in m.to for m in mail.outbox)


def test_a_step_with_requests_waiting_at_it_is_not_removed(client, chain, dean, make_user, venue, aware):
    from modules.bookings import services as bookings

    booking = bookings.request_booking(make_user("fac@test.example", "faculty"), venue, aware(2, "10:00"), aware(2, "11:00"), "Meeting", kind="meeting")
    step = chain.steps.get()
    client.force_login(dean)
    response = client.post(f"/portal/settings/approvals/{chain.pk}/", {"action": "remove", "step": str(step.pk)}, follow=True)
    assert ApprovalStep.objects.filter(pk=step.pk).exists()
    assert "1 request is waiting at it" in response.content.decode()
    approvals.decide(make_user("office@test.example", "office_staff"), booking, "approve")
    assert client.post(f"/portal/settings/approvals/{chain.pk}/", {"action": "remove", "step": str(step.pk)}).status_code == 302
    assert not ApprovalStep.objects.filter(pk=step.pk).exists()


def test_the_step_form_cannot_make_the_super_admin_an_approver(client, chain, dean):
    client.force_login(dean)
    response = client.post(f"/portal/settings/approvals/{chain.pk}/", {"order": 2, "label": "Platform check", "role": "super_admin", "scope": "any"})
    assert response.status_code == 200 and chain.steps.count() == 1


# --- the audit log: office staff, the Dean and the super admin read it ------------------------------------

def test_office_staff_the_dean_and_the_super_admin_read_the_audit_log_and_nobody_else(client, admin, clerk, dean, student, faculty):
    for person in (admin, clerk, dean):
        client.force_login(person)
        assert client.get("/portal/settings/audit/").status_code == 200
    for person in (student.user, faculty.user):
        client.force_login(person)
        assert client.get("/portal/settings/audit/").status_code == 403
        assert client.get("/portal/settings/people/").status_code == 403


# --- no module gives the super admin a way into private records --------------------------------------------

ROLE_GATED_PAGES = ["attendance:leave_approvals", "timetable:versions", "phd:office", "bookings:approvals", "electives:windows",
                    "assessments:office", "grievance:queue", "grievance:ethics_queue"]


@pytest.mark.parametrize("name", ROLE_GATED_PAGES)
def test_a_teacher_who_is_also_a_super_admin_gets_no_module_page_from_the_admin_role(client, make_user, name):
    from django.urls import reverse

    person = make_user("teacher-admin@test.example", "faculty", "super_admin")
    client.force_login(person)
    assert client.get(reverse(name)).status_code == 403


def test_the_super_admin_is_neither_a_grievance_handler_nor_an_ethics_reviewer(admin, dean):
    from types import SimpleNamespace

    from modules.grievance import services as grievances

    for category in ("conduct", "fees"):
        assert grievances.is_handler(admin, SimpleNamespace(category=category)) is False
    assert grievances.is_handler(dean, SimpleNamespace(category="conduct")) is True
    assert grievances.is_reviewer(admin) is False and grievances.is_reviewer(dean) is True
    assert grievances.visible_to(admin).count() == 0


def test_no_module_names_the_super_admin_or_the_superuser_flag_in_an_access_check():
    """A guard rail: the platform admin runs accounts and settings, so no feature module may list it (or is_superuser) as a role that
    reads or writes private records. The website module is the one place that names it, for the editor group in Wagtail."""
    from pathlib import Path

    from django.conf import settings

    base = Path(settings.BASE_DIR) / "modules"
    found = []
    for path in base.rglob("*"):
        parts = path.relative_to(base).parts
        if path.suffix not in {".py", ".html"} or "tests" in parts or "migrations" in parts or parts[0] == "website":
            continue
        text = path.read_text(encoding="utf-8")
        if "super_admin" in text or "is_superuser" in text:
            found.append("/".join(parts))
    assert found == []
