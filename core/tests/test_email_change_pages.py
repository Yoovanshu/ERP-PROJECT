"""The pages of the email change: My account, the person page, the queue, and the places that must not change an email."""
import pytest
from django.test import Client
from django.urls import reverse

from core import email_change
from core.forms import AccountForm
from core.models import EmailChange

from .account_cast import build_cast, fresh, login, path_of
from .test_email_change import NEW, fresh_status, the_link



@pytest.fixture
def cast(make_user):
    return build_cast(make_user)


@pytest.fixture
def asked(cast):
    """A change of the student's sign-in email that the office asked for, waiting for a decision."""
    return email_change.request_change(cast.person, NEW, cast.office, "Her old college address stopped working")


# --- no other way to change a sign-in email -------------------------------------------------------------

def test_my_account_form_and_the_settings_pages_do_not_change_the_email(cast):
    assert "email" not in AccountForm().fields
    client = login(Client(), cast.person)
    client.post("/portal/account/", {"first_name": "Pat", "last_name": "X", "phone": "", "email": "hacked@elsewhere.example"})
    assert fresh(cast.person).email == "pat@test.example"
    office = login(Client(), cast.office, "office")
    office.post(reverse("core:settings_person", args=[cast.person.pk]), {"action": "update", "email": "hacked@elsewhere.example"})
    assert fresh(cast.person).email == "pat@test.example"


def test_the_django_admin_keeps_the_email_read_only():
    from django.contrib import admin

    from core.models import User

    model_admin = admin.site._registry[User]
    assert "email" in model_admin.get_readonly_fields(None, obj=object())


# --- the pages --------------------------------------------------------------------------------------------

def test_my_account_asks_for_a_new_email_and_lists_the_request(cast):
    client = login(Client(), cast.person)
    assert b"Change my sign-in email" in client.get("/portal/account/").content
    assert client.get("/portal/account/email/").status_code == 200
    taken = client.post("/portal/account/email/", {"new_email": "dean@test.example"})
    assert taken.status_code == 200 and b"cannot be used" in taken.content
    posted = client.post("/portal/account/email/", {"new_email": NEW, "reason": "New college address"}, follow=True)
    assert posted.status_code == 200 and NEW.encode() in posted.content and b"Requests in progress" in posted.content
    assert EmailChange.objects.get().requested_by == cast.person


def test_the_email_change_page_needs_a_signed_in_person_who_has_passed_two_step(cast):
    assert Client().get("/portal/account/email/").status_code == 302
    stuck = Client()
    stuck.post("/accounts/login/", {"username": cast.person.email, "password": "fcb-test-2026"})
    assert stuck.get("/portal/account/email/")["Location"].startswith("/accounts/two-step/")


def test_the_person_page_offers_the_email_change_to_those_who_may_manage_the_person(cast):
    office = login(Client(), cast.office, "office")
    ask = reverse("core:settings_ask_for_person", args=[cast.person.pk, "email"])
    assert office.post(ask, {"new_email": NEW, "reason": ""}).status_code == 302 and not EmailChange.objects.exists()
    assert office.post(ask, {"new_email": NEW, "reason": "Checked her ID card"}).status_code == 302
    assert EmailChange.objects.get().requested_by == cast.office
    page = office.get(reverse("core:settings_person", args=[cast.person.pk])).content.decode()
    assert "Requests in progress" in page and "Change of sign-in email to" in page
    assert office.post(reverse("core:settings_ask_for_person", args=[cast.dean.pk, "email"]), {"new_email": NEW, "reason": "x"}).status_code == 403
    for person in (cast.person, cast.teacher):
        assert login(Client(), person).post(ask, {"new_email": NEW, "reason": "x"}).status_code == 403


def test_the_queue_shows_the_new_address_and_the_reason_and_the_dean_approves_there(cast, asked):
    client = login(Client(), cast.dean, "office")
    page = client.get(reverse("core:account_requests")).content.decode()
    assert NEW in page and "Her old college address stopped working" in page and "Change sign-in email" in page
    decide = reverse("core:account_request_decide", args=["email", asked.pk])
    assert client.post(decide, {"decision": "approve", "identity_checked": "on"}).status_code == 302
    assert fresh_status(asked) == "approved" and Client().get(path_of(the_link())).status_code == 200
    assert login(Client(), cast.clerk).post(decide, {"decision": "approve", "identity_checked": "on"}).status_code == 403
