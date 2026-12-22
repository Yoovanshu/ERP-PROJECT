"""What the session holds about a grievance: nothing for a signed-in person's anonymous one, and a short idle limit for everyone else."""
import pytest
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from modules.grievance import services, tracking
from modules.grievance.models import Grievance

TEXT = "The water cooler on the second floor has not worked for four days now."
NEW = {"category": "academic", "subject": "Marks not shown", "description": TEXT, "anonymous": "on"}
KEYS = (tracking.TRACK_KEY, tracking.TRACK_AT, tracking.RECEIPT_KEY)


@pytest.fixture(autouse=True)
def fresh_limits():
    """The public form allows 8 grievances an hour per connection, counted in the cache, which tests in one run share."""
    cache.clear()
    yield
    cache.clear()


def _age(client, minutes):
    """Make the device look as if it was last used `minutes` ago."""
    session = client.session
    session[tracking.TRACK_AT] = timezone.now().timestamp() - minutes * 60
    if tracking.RECEIPT_KEY in session:
        session[tracking.RECEIPT_KEY] = {**session[tracking.RECEIPT_KEY], "at": session[tracking.TRACK_AT]}
    session.save()


def _anonymous_public(client):
    """A visitor who is not signed in raises an anonymous grievance. Returns it, with the access code on it (kept in the receipt)."""
    client.post(reverse("grievance:public"), {**NEW, "name": "", "email": ""})
    item = Grievance.objects.get()
    item.plain_access_code = client.session[tracking.RECEIPT_KEY]["code"]
    return item


def _code(page):
    return page.split('class="stub__code">')[1].split("<")[0]


# --- a signed-in person's anonymous grievance leaves nothing in the session --------------------------------------------------

def test_a_signed_in_persons_anonymous_grievance_is_shown_in_the_reply_and_stored_nowhere_in_the_session(db, student, client):
    client.force_login(student.user)
    response = client.post(reverse("grievance:new"), NEW)
    item = Grievance.objects.get()
    page = response.content.decode()
    assert response.status_code == 200 and item.ticket_no in page and services.find(item.ticket_no, _code(page)) == item
    assert "no-store" in response["Cache-Control"]
    assert not any(key in client.session for key in KEYS)  # nothing beside the account's number
    assert "_auth_user_id" in client.session
    assert client.get(reverse("grievance:received")).status_code == 302  # and no receipt to open again
    assert client.get(reverse("grievance:track")).context["item"] is None


def test_the_code_shown_in_the_reply_opens_the_grievance_from_another_device(db, student, client):
    client.force_login(student.user)
    page = client.post(reverse("grievance:new"), NEW).content.decode()
    item = Grievance.objects.get()
    code = _code(page)
    assert services.find(item.ticket_no, code) == item
    stranger = client.__class__()
    stranger.post(reverse("grievance:track"), {"action": "find", "ticket": item.ticket_no, "code": code})
    assert stranger.get(reverse("grievance:track")).context["item"] == item


def test_a_signed_in_person_who_stays_anonymous_on_the_public_form_also_leaves_nothing_in_the_session(db, student, client):
    client.force_login(student.user)
    response = client.post(reverse("grievance:public"), NEW)
    item = Grievance.objects.get()
    assert response.status_code == 200 and services.find(item.ticket_no, _code(response.content.decode())) == item
    assert not any(key in client.session for key in KEYS)


def test_a_signed_in_person_who_gives_their_name_still_gets_the_receipt_and_the_portal_ticket(db, student, client):
    client.force_login(student.user)
    response = client.post(reverse("grievance:new"), {**NEW, "anonymous": ""})
    item = Grievance.objects.get()
    assert response.status_code == 302 and response["Location"] == reverse("grievance:ticket", args=[item.pk])
    assert item.submitted_by == student.user


# --- the ticket opened on a device is forgotten after 15 minutes of no use ---------------------------------------------------

def test_a_person_not_signed_in_still_follows_their_anonymous_grievance_on_the_same_device(db, client):
    item = _anonymous_public(client)
    assert client.session[tracking.TRACK_KEY] == str(item.pk) and tracking.TRACK_AT in client.session
    page = client.get(reverse("grievance:received")).content.decode()
    assert item.ticket_no in page and "Close this ticket on this device" in page  # told what to do on a shared computer
    assert client.get(reverse("grievance:track")).context["item"] == item


def test_the_ticket_is_closed_after_fifteen_minutes_of_no_use(db, client):
    item = _anonymous_public(client)
    _age(client, tracking.IDLE_MINUTES + 1)
    response = client.get(reverse("grievance:track"))
    assert response.context["item"] is None and response.context["expired"] is True
    assert item.subject not in response.content.decode()
    assert not any(key in client.session for key in KEYS)  # cleared, not only hidden


def test_using_the_page_keeps_the_ticket_open_because_the_limit_counts_idle_time(db, client):
    item = _anonymous_public(client)
    _age(client, tracking.IDLE_MINUTES - 5)
    assert client.get(reverse("grievance:track")).context["item"] == item  # used: the clock starts again
    _age(client, tracking.IDLE_MINUTES - 5)
    assert client.get(reverse("grievance:track")).context["item"] == item


def test_a_reply_after_the_limit_is_refused_and_nothing_is_posted(db, client):
    item = _anonymous_public(client)
    _age(client, tracking.IDLE_MINUTES + 1)
    client.post(reverse("grievance:track"), {"action": "reply", "body": "Any news?"})
    assert not item.messages.exists()


def test_a_reply_inside_the_limit_is_posted(db, client):
    item = _anonymous_public(client)
    client.post(reverse("grievance:track"), {"action": "reply", "body": "Any news?"})
    assert item.messages.get().body == "Any news?"


def test_a_session_from_before_the_limit_existed_is_refused(db, client):
    item = _anonymous_public(client)
    session = client.session
    del session[tracking.TRACK_AT]
    session.save()
    assert client.get(reverse("grievance:track")).context["item"] is None
    assert item.pk  # the grievance itself is untouched


def test_an_old_receipt_is_not_shown_and_its_code_is_cleared(db, client):
    item = _anonymous_public(client)
    _age(client, tracking.IDLE_MINUTES + 1)
    assert client.get(reverse("grievance:received")).status_code == 302
    assert tracking.RECEIPT_KEY not in client.session
    assert services.find(item.ticket_no, item.plain_access_code) == item  # the person can still open it with the code they were given


def test_opening_a_ticket_with_its_code_is_also_forgotten_after_the_limit(db, client):
    item = services.submit("other", "Chairs", TEXT, name="Rekha")
    client.post(reverse("grievance:track"), {"action": "find", "ticket": item.ticket_no, "code": item.plain_access_code})
    assert client.get(reverse("grievance:track")).context["item"] == item
    _age(client, tracking.IDLE_MINUTES + 1)
    assert client.get(reverse("grievance:track")).context["item"] is None


def test_closing_the_ticket_on_this_device_clears_everything(db, client):
    _anonymous_public(client)
    client.post(reverse("grievance:track"), {"action": "forget"})
    assert not any(key in client.session for key in KEYS)


# --- the words on the form and on the ticket say what the code does -------------------------------------------------------------

def test_the_signed_in_form_does_not_promise_the_portal_shows_an_anonymous_grievance(db, student, client):
    client.force_login(student.user)
    page = client.get(reverse("grievance:new")).content.decode()
    assert "does not show in your portal" in page and "only you can open it there" not in page


def test_the_note_box_says_the_committee_and_the_dean_read_committee_only_notes(db, committee_user, client):
    item = services.submit("other", "Chairs", TEXT, name="Rekha")
    client.force_login(committee_user)
    page = client.get(reverse("grievance:ticket", args=[item.pk])).content.decode()
    assert "Only the committee and the Dean see this note" in page
    assert "the committee and the office see" not in page
    assert "Nothing is sent to them" in page  # a ticket with no account and no email


@pytest.fixture
def committee_user(make_user):
    return make_user("committee@test.example", "faculty", "grievance_committee", first_name="Committee")
