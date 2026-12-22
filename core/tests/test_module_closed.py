"""A module switched off in Settings, Modules closes its pages (404), and the pages the rest of the site stands on stay open.

The switch used to hide only menus, cards and jobs. The runbook tells the super admin to switch a
module off to stop a page that is being abused, so the page itself must go. Data is never deleted; switching back on opens the pages again.
"""
import pytest
from django.test import Client
from django.urls import reverse

from core.models import ModuleFlag
from core.modules import registry
from core.module_switch import closed_module
from modules.privacy import services as privacy_services


@pytest.fixture(autouse=True)
def fresh_switches(db):
    registry.forget_flags()
    yield
    registry.forget_flags()


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin", first_name="Asha")


def switch(key, on):
    ModuleFlag.objects.update_or_create(key=key, defaults={"enabled": on})
    registry.forget_flags()


def signed_in(user, portal="student"):
    client = Client(HTTP_HOST="127.0.0.1")
    client.force_login(user)
    session = client.session
    session["portal"], session["two_step_ok"] = portal, True
    session.save()
    return client


PORTAL_PAGES = [("fees", "fees:mine"), ("services", "services:desk"), ("notices", "notices:inbox"), ("privacy", "privacy:my_data")]
PUBLIC_PAGES = [("notices", "notices:list"), ("grievance", "grievance:public"), ("placements", "placements:public"), ("spaces", "spaces:campus"),
                ("phd", "phd:public")]


@pytest.mark.parametrize("key,name", PORTAL_PAGES)
def test_a_portal_page_of_a_switched_off_module_answers_404_and_opens_again_when_switched_on(key, name, student):
    privacy_services.acknowledge(student.user)
    client = signed_in(student.user)
    assert client.get(reverse(name)).status_code == 200
    switch(key, False)
    assert client.get(reverse(name)).status_code == 404
    switch(key, True)
    assert client.get(reverse(name)).status_code == 200


@pytest.mark.parametrize("key,name", PUBLIC_PAGES)
def test_a_public_page_of_a_switched_off_module_answers_404_too(key, name, db):
    client = Client(HTTP_HOST="127.0.0.1")
    assert client.get(reverse(name)).status_code == 200
    switch(key, False)
    assert client.get(reverse(name)).status_code == 404
    switch(key, True)
    assert client.get(reverse(name)).status_code == 200


def test_a_form_sent_to_a_switched_off_module_is_refused_and_changes_nothing(student, office):
    from modules.grievance.models import Grievance

    client = Client(HTTP_HOST="127.0.0.1")
    form = {"category": "other", "subject": "Broken lift", "description": "The lift in block A has been broken for a week.",
            "anonymous": "on"}
    assert client.post(reverse("grievance:public"), form).status_code == 302  # on: the form is accepted and the receipt follows
    assert Grievance.objects.count() == 1
    switch("grievance", False)
    assert client.post(reverse("grievance:public"), form).status_code == 404
    assert Grievance.objects.count() == 1


def test_the_check_of_an_issued_letter_stays_open_while_the_service_desk_is_off(db):
    switch("services", False)
    client = Client(HTTP_HOST="127.0.0.1")
    assert client.get(reverse("services:verify")).status_code == 200
    assert client.get(reverse("services:verify_token", args=["no-such-token"])).status_code == 404  # an unknown token, not a closed module
    assert closed_module(reverse("services:verify_token", args=["abc"])) is None
    assert closed_module(reverse("services:desk")) == "services"


def test_the_public_privacy_notice_stays_readable_while_the_privacy_module_is_off(db):
    switch("privacy", False)
    assert Client(HTTP_HOST="127.0.0.1").get(reverse("privacy:notice")).status_code == 200


def test_signed_in_people_are_not_sent_to_a_closed_notice_page_when_privacy_is_off(student):
    from modules.privacy.models import PrivacyNotice

    PrivacyNotice.objects.create(version="1.0", title="Privacy notice", body="## Hello\n\nThis is the notice text for the tests, long enough.", is_current=True)
    client = signed_in(student.user)
    assert client.get("/portal/student/").status_code == 302  # with the module on, the notice comes first
    switch("privacy", False)
    assert client.get("/portal/student/").status_code == 200  # with it off there is no page to send people to
    switch("privacy", True)
    assert client.get("/portal/student/").status_code == 302


@pytest.mark.parametrize("key", ["core", "academics", "people", "website"])
def test_the_modules_the_site_stands_on_are_never_closed(key):
    assert registry.get(key) is not None
    page = {"core": "core:login", "academics": "academics:programmes", "people": "people:directory", "website": "website:search"}[key]
    switch(key, False)
    assert closed_module(reverse(page)) is None


def test_the_modules_page_still_works_with_modules_off_and_can_switch_them_back_on(admin, student):
    client = signed_in(admin, "admin")
    switch("fees", False)
    switch("services", False)
    page = client.get(reverse("core:settings_modules"))
    assert page.status_code == 200 and b"Fees" in page.content
    assert client.post(reverse("core:settings_modules"), {"key": "fees", "enabled": "on"}).status_code == 302
    assert registry.is_enabled("fees")
    privacy_services.acknowledge(student.user)
    assert signed_in(student.user).get(reverse("fees:mine")).status_code == 200


def test_the_data_of_a_switched_off_module_stays_in_the_database(student, office):
    from modules.grievance import services as grievance
    from modules.grievance.models import Grievance

    grievance.submit("other", "Broken lift", "The lift in block A has been broken for a week.", user=student.user)
    switch("grievance", False)
    assert Grievance.objects.count() == 1


@pytest.mark.parametrize("key", ["core", "academics", "people"])
def test_a_hand_made_request_cannot_switch_off_a_module_the_site_stands_on(key, admin):
    client = signed_in(admin, "admin")
    assert client.post(reverse("core:settings_modules"), {"key": key}).status_code == 403
    assert not ModuleFlag.objects.filter(key=key, enabled=False).exists()
