"""The pages of the two-step reset: the lost-phone link, the queue for the Dean and the super admin, the decision form, the person page and My account."""
import pytest
from django.test import Client
from django.urls import reverse

from core import account_requests, two_step_reset
from core.models import TwoStepReset
from core.tests.helpers import sign_in

from .account_cast import build_cast, fresh, login, turn_on_two_step


@pytest.fixture
def cast(make_user):
    return build_cast(make_user)


@pytest.fixture
def asked(cast):
    """A reset the office asked for on behalf of the student, waiting for a decision."""
    return two_step_reset.request_reset(cast.person, cast.office, "Checked her ID card at the counter")


def story(person):
    return list(TwoStepReset.objects.filter(user=person))


def fresh_status(reset):
    return TwoStepReset.objects.get(pk=reset.pk).status


def stuck(user):
    """A browser signed in with the password and waiting at the two-step page."""
    client = Client()
    assert sign_in(client, user.email).status_code == 302
    return client


def test_the_two_step_page_offers_the_lost_phone_link_and_the_recovery_code_link(cast):
    page = stuck(cast.person).get("/accounts/two-step/").content.decode()
    assert "I have lost my phone and my recovery codes" in page and "Use a recovery code instead" in page


def test_a_person_stuck_at_the_two_step_page_asks_for_a_reset(cast):
    client = stuck(cast.person)
    assert client.get("/accounts/two-step/lost/").status_code == 200
    posted = client.post("/accounts/two-step/lost/", {"reason": "My phone fell in the river"}, follow=True)
    assert posted.status_code == 200 and b"Your request is waiting" in posted.content
    reset = TwoStepReset.objects.get(user=cast.person)
    assert reset.requested_by == cast.person and reset.reason == "My phone fell in the river"
    assert fresh(cast.person).two_step_enabled and not client.session.get("two_step_ok")  # nothing opened
    assert client.get("/portal/account/").status_code == 302  # still stuck at the code page


def test_a_person_who_is_not_stuck_is_sent_to_my_account(cast, client, make_user):
    login(client, cast.person)
    assert client.get("/accounts/two-step/lost/")["Location"] == "/portal/account/"
    plain = make_user("plain@test.example", "student")
    other = login(Client(), plain)
    assert other.get("/accounts/two-step/lost/")["Location"] == "/portal/account/"
    assert Client().get("/accounts/two-step/lost/").status_code == 302


def test_the_queue_opens_only_for_the_dean_and_the_super_admin(cast, asked):
    url = reverse("core:account_requests")
    for person, portal in ((cast.dean, "office"), (cast.admin, "admin")):
        page = login(Client(), person, portal).get(url)
        assert page.status_code == 200 and b"Checked her ID card at the counter" in page.content and b"I have checked who this is" in page.content
    for person in (cast.office, cast.teacher, cast.person):
        assert login(Client(), person).get(url).status_code == 403
    assert Client().get(url).status_code == 302


def test_the_requester_and_the_person_do_not_see_it_in_their_own_queue(cast):
    two_step_reset.request_reset(cast.person, cast.dean, "Checked at the counter")
    assert account_requests.waiting_for(cast.dean) == []
    assert len(account_requests.waiting_for(cast.admin)) == 1 and len(account_requests.waiting_for(cast.other_dean)) == 1
    assert account_requests.waiting_count(cast.dean) == 0 and account_requests.waiting_count(cast.admin) == 1 and account_requests.waiting_count(cast.office) == 0


def test_the_sidebar_shows_the_queue_to_the_dean_and_the_super_admin_with_a_count(cast, asked):
    assert b"Account requests" in login(Client(), cast.dean, "office").get("/portal/office/").content
    assert b"Account requests" in login(Client(), cast.admin, "admin").get("/portal/admin/").content
    assert b"Account requests" not in login(Client(), cast.office, "office").get("/portal/office/").content


def decide_url(reset):
    return reverse("core:account_request_decide", args=["two-step", reset.pk])


def test_the_decision_form_needs_the_box_and_works_for_the_dean(cast, asked):
    client = login(Client(), cast.dean, "office")
    assert client.post(decide_url(asked), {"decision": "approve"}).status_code == 302
    assert fresh_status(asked) == "pending"  # no box ticked: nothing happened
    assert client.post(decide_url(asked), {"decision": "approve", "identity_checked": "on"}).status_code == 302
    assert fresh_status(asked) == "approved" and not fresh(cast.person).two_step_enabled


def test_turning_down_from_the_page_needs_a_reason(cast, asked):
    client = login(Client(), cast.admin, "admin")
    client.post(decide_url(asked), {"decision": "reject", "note": ""})
    assert fresh_status(asked) == "pending"
    client.post(decide_url(asked), {"decision": "reject", "note": "Not convinced"})
    assert fresh_status(asked) == "rejected"


@pytest.mark.parametrize("who", ["office", "clerk", "teacher", "person"])
def test_the_decision_address_refuses_everyone_without_the_role(cast, asked, who):
    assert login(Client(), getattr(cast, who)).post(decide_url(asked), {"decision": "approve", "identity_checked": "on"}).status_code == 403
    assert fresh_status(asked) == "pending"


def test_the_requester_who_is_a_dean_gets_403_on_the_decision_address(cast):
    reset = two_step_reset.request_reset(cast.person, cast.dean, "Checked at the counter")
    response = login(Client(), cast.dean, "office").post(decide_url(reset), {"decision": "approve", "identity_checked": "on"})
    assert response.status_code == 403 and fresh_status(reset) == "pending"


def test_a_kind_that_does_not_exist_is_a_404(cast, asked):
    assert login(Client(), cast.dean, "office").post(reverse("core:account_request_decide", args=["nonsense", asked.pk]), {}).status_code == 404


def test_office_staff_ask_from_the_person_page_and_the_dean_is_not_theirs_to_ask_for(cast):
    client = login(Client(), cast.office, "office")
    page = client.get(reverse("core:settings_person", args=[cast.person.pk])).content.decode()
    assert "Ask for a two-step reset" in page and "Ask to change the sign-in email" in page
    ask = reverse("core:settings_ask_for_person", args=[cast.person.pk, "two-step"])
    assert client.post(ask, {"reason": ""}).status_code == 302 and not story(cast.person)  # a reason is needed
    assert client.post(ask, {"reason": "Checked her ID card"}).status_code == 302 and len(story(cast.person)) == 1
    dean_page = client.get(reverse("core:settings_person", args=[cast.dean.pk])).content.decode()
    assert "Ask for a two-step reset" not in dean_page and "Office staff can do this only" in dean_page
    turn_on_two_step(cast.dean)
    assert client.post(reverse("core:settings_ask_for_person", args=[cast.dean.pk, "two-step"]), {"reason": "x"}).status_code == 403
    own = reverse("core:settings_ask_for_person", args=[cast.office.pk, "two-step"])
    assert client.post(own, {"reason": "x"}).status_code == 403


def test_people_without_a_settings_portal_cannot_ask_from_the_person_page(cast):
    ask = reverse("core:settings_ask_for_person", args=[cast.person.pk, "two-step"])
    for person in (cast.person, cast.teacher):
        assert login(Client(), person).post(ask, {"reason": "x"}).status_code == 403
    assert Client().post(ask, {"reason": "x"}).status_code == 302
    assert not story(cast.person)


def test_my_account_lists_the_request_in_progress_and_the_person_can_cancel_it(cast, asked):
    client = login(Client(), cast.person)
    page = client.get("/portal/account/").content.decode()
    assert "Requests in progress" in page and "Reset of two-step sign-in" in page
    cancel = reverse("core:account_request_cancel", args=["two-step", asked.pk])
    assert login(Client(), cast.teacher).post(cancel).status_code == 403
    assert client.post(cancel).status_code == 302 and fresh_status(asked) == "cancelled"
