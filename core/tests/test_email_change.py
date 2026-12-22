"""Changing the email someone signs in with: two people, then a confirmation from the new address. Nothing changes before that."""
import datetime
import uuid

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.test import Client
from django.utils import timezone

from core import account_requests, email_change
from core.models import AuditEvent, EmailChange, Notification
from core.tokens import email_change_tokens

from .account_cast import build_cast, fresh, links_in, login, path_of

NEW = "pat.new@elsewhere.example"


@pytest.fixture
def cast(make_user):
    return build_cast(make_user)


@pytest.fixture
def asked(cast):
    """A change of the student's sign-in email that the office asked for, waiting for a decision."""
    return email_change.request_change(cast.person, NEW, cast.office, "Her old college address stopped working")


@pytest.fixture
def approved(cast, asked):
    mail.outbox.clear()
    email_change.decide(cast.dean, asked, True)
    asked.refresh_from_db()
    return asked


def the_link():
    """The confirmation link as it was emailed to the new address."""
    sent = [m for m in mail.outbox if m.to == [NEW]]
    assert len(sent) == 1, [m.to for m in mail.outbox]
    return links_in(sent[0].body)[0]


# --- asking ----------------------------------------------------------------------------------------------

def test_the_person_can_ask_and_nothing_changes(cast):
    change = email_change.request_change(cast.person, NEW.upper(), cast.person)
    assert change.status == "pending" and change.new_email == NEW and change.old_email == "pat@test.example"
    assert fresh(cast.person).email == "pat@test.example" and change.expires_at > timezone.now() + datetime.timedelta(days=6)


def test_an_address_must_be_valid_new_and_free(cast, make_user):
    make_user("taken@test.example", "student")
    for bad, words in (("not-an-address", "full email"), ("pat@test.example", "already the sign-in email"),
                       ("TAKEN@test.example", "cannot be used"), ("", "full email")):
        with pytest.raises(ValueError, match=words):
            email_change.request_change(cast.person, bad, cast.person)
    assert not EmailChange.objects.exists()


def test_the_taken_address_answer_does_not_name_the_other_account(cast, make_user):
    make_user("taken@test.example", "student")
    with pytest.raises(ValueError) as problem:
        email_change.request_change(cast.person, "taken@test.example", cast.person)
    assert "taken" not in str(problem.value) and "account" in str(problem.value)


def test_asking_for_someone_else_needs_a_reason_and_the_right_to_manage(cast):
    with pytest.raises(ValueError, match="Write why"):
        email_change.request_change(cast.person, NEW, cast.office, "")
    for target in (cast.dean, cast.admin):
        with pytest.raises(PermissionDenied):
            email_change.request_change(target, NEW, cast.office, "I know them")
    with pytest.raises(PermissionDenied):
        email_change.request_change(cast.person, NEW, cast.teacher, "x")
    assert not EmailChange.objects.exists()


def test_only_one_change_is_open_at_a_time(cast, asked):
    with pytest.raises(ValueError, match="already open"):
        email_change.request_change(cast.person, "another@elsewhere.example", cast.person)


def test_asking_is_audited_with_masked_summaries_and_the_right_people_are_told(cast):
    mail.outbox.clear()
    change = email_change.request_change(cast.person, NEW, cast.office, "Old address stopped working")
    row = AuditEvent.objects.get(object_type="core.EmailChange", object_id=str(change.pk))
    assert row.changes["after"]["new_email"] == NEW and row.changes["after"]["old_email"] == "pat@test.example"
    assert "p***@test.example" in row.summary and "p***@elsewhere.example" in row.summary
    assert "pat@test.example" not in row.summary and NEW not in row.summary
    told = {n.user.email for n in Notification.objects.filter(title__startswith="Sign-in email change waiting")}
    assert told == {cast.dean.email, cast.other_dean.email, cast.admin.email}
    assert Notification.objects.filter(user=cast.person, title__startswith="A change of your sign-in email was asked").exists()


# --- who may decide -------------------------------------------------------------------------------------

def test_the_requester_cannot_approve(cast):
    change = email_change.request_change(cast.person, NEW, cast.dean, "Checked at the counter")
    with pytest.raises(PermissionDenied, match="You made this request"):
        email_change.decide(cast.dean, change, True)
    assert fresh_status(change) == "pending"


def test_the_person_cannot_approve_their_own_change(cast):
    change = email_change.request_change(cast.person, NEW, cast.office, "Checked at the counter")
    with pytest.raises(PermissionDenied, match="about their own account"):
        email_change.decide(cast.person, change, True)
    assert fresh_status(change) == "pending"


@pytest.mark.parametrize("who", ["clerk", "office", "teacher"])
def test_office_staff_and_everyone_else_cannot_approve(cast, asked, who):
    with pytest.raises(PermissionDenied):
        email_change.decide(getattr(cast, who), asked, True)
    assert fresh_status(asked) == "pending"


@pytest.mark.parametrize("who", ["dean", "other_dean", "admin"])
def test_a_dean_or_the_super_admin_can_approve(cast, asked, who):
    assert email_change.decide(getattr(cast, who), asked, True).status == "approved"
    assert fresh(cast.person).email == "pat@test.example"  # approving does not change it yet


def test_an_expired_request_cannot_be_approved(cast, asked):
    EmailChange.objects.filter(pk=asked.pk).update(expires_at=timezone.now() - datetime.timedelta(seconds=1))
    with pytest.raises(ValueError, match="expired"):
        email_change.decide(cast.dean, asked, True)
    assert fresh_status(asked) == "expired" and not [m for m in mail.outbox if m.to == [NEW]]


def test_turning_down_needs_a_reason_and_changes_nothing(cast, asked):
    with pytest.raises(ValueError, match="Say why"):
        email_change.decide(cast.dean, asked, False, "")
    result = email_change.decide(cast.dean, asked, False, "We could not check who this is")
    assert result.status == "rejected" and fresh(cast.person).email == "pat@test.example"
    assert Notification.objects.filter(user=cast.person, title="Sign-in email change turned down").exists()
    assert not [m for m in mail.outbox if m.to == [NEW]]


def test_the_address_may_not_be_taken_by_another_account_by_the_time_it_is_approved(cast, asked, make_user):
    make_user(NEW, "student")
    with pytest.raises(ValueError, match="belongs to another account"):
        email_change.decide(cast.dean, asked, True)
    assert fresh_status(asked) == "pending"


# --- approval sends the two emails and still changes nothing ------------------------------------------------

def test_approval_sends_a_link_to_the_new_address_and_a_notice_to_the_old_one(cast, approved):
    assert fresh(cast.person).email == "pat@test.example"
    to_new = [m for m in mail.outbox if m.to == [NEW]]
    to_old = [m for m in mail.outbox if m.to == ["pat@test.example"] and "sign-in email" in m.subject]
    assert len(to_new) == 1 and "/accounts/confirm-email/" in to_new[0].body and "works once and for 3 days" in to_new[0].body
    assert len(to_old) == 1
    assert ("A change of the sign-in email for your account to p***@elsewhere.example was approved. "
            "If you did not ask for this, contact the department office.") in to_old[0].body
    assert NEW not in to_old[0].body  # the old address learns only the masked new one


def test_the_decision_is_audited_and_the_link_never_is(cast, approved):
    row = AuditEvent.objects.get(action="approve", object_id=str(approved.pk))
    assert row.actor == cast.dean and row.changes == {"before": {"status": "pending"}, "after": {"status": "approved"}}
    token = path_of(the_link()).rstrip("/").rsplit("/", 1)[1]
    everything = str(AuditEvent.objects.values_list("summary", "changes"))
    assert "confirm-email" not in everything and token not in everything


def test_the_person_and_the_requester_and_the_approver_are_told_of_the_approval(cast, approved):
    titles = {(n.user.email, n.title) for n in Notification.objects.all()}
    assert (cast.person.email, "A change of your sign-in email was approved") in titles
    assert (cast.office.email, "Sign-in email change approved") in titles
    assert (cast.dean.email, "You approved a sign-in email change") in titles


# --- confirming from the new address -----------------------------------------------------------------------

def test_opening_the_link_shows_a_button_and_changes_nothing(cast, approved):
    page = Client().get(path_of(the_link()))
    assert page.status_code == 200 and NEW.encode() in page.content and b"Use this address to sign in" in page.content
    assert fresh(cast.person).email == "pat@test.example" and fresh_status(approved) == "approved"


def test_confirming_changes_the_email_ends_every_session_and_tells_both_addresses(cast, approved):
    link = the_link()
    browser = login(Client(), cast.person)
    assert browser.get("/portal/account/").status_code == 200
    mail.outbox.clear()
    anonymous = Client()  # the new address's owner need not be signed in
    done = anonymous.post(path_of(link))
    assert done.status_code == 200 and NEW.encode() in done.content
    person = fresh(cast.person)
    assert person.email == NEW and person.check_password("fcb-test-2026")  # the password is the same
    assert browser.get("/portal/account/")["Location"].startswith("/accounts/login/")  # signed out everywhere
    change = EmailChange.objects.get(pk=approved.pk)
    assert change.status == "confirmed" and change.confirmed_at
    assert sorted(address for m in mail.outbox for address in m.to if address in (NEW, "pat@test.example")) == sorted([NEW, "pat@test.example"])
    old_notice = next(m for m in mail.outbox if m.to == ["pat@test.example"])
    assert "p***@elsewhere.example" in old_notice.body and "contact the department office" in old_notice.body
    sign_in = Client()
    assert sign_in.post("/accounts/login/", {"username": NEW, "password": "fcb-test-2026"}).status_code == 302
    assert Client().post("/accounts/login/", {"username": "pat@test.example", "password": "fcb-test-2026"}).status_code == 200  # the old address is not a login any more


def test_confirming_is_audited_with_masked_summaries_and_full_before_and_after(cast, approved):
    Client().post(path_of(the_link()))
    row = AuditEvent.objects.get(object_type="core.User", object_id=str(cast.person.pk), summary__startswith="Sign-in email changed")
    assert row.changes == {"before": {"email": "pat@test.example"}, "after": {"email": NEW}}
    assert "p***@test.example" in row.summary and "p***@elsewhere.example" in row.summary and NEW not in row.summary
    assert AuditEvent.objects.filter(action="sessions_ended", object_id=str(cast.person.pk)).exists()


def test_the_link_works_once(cast, approved):
    link = the_link()
    assert Client().post(path_of(link)).status_code == 200
    assert Client().post(path_of(link)).status_code == 400
    assert Client().get(path_of(link)).status_code == 400
    assert fresh(cast.person).email == NEW


def test_a_wrong_token_or_another_changes_id_fails_and_counts_as_a_bad_link(cast, approved):
    good = path_of(the_link())
    uuid_part, token = good.rstrip("/").rsplit("/", 2)[-2:]
    other = uuid.UUID("12345678-1234-5678-1234-567812345678")
    for bad in (f"/accounts/confirm-email/{uuid_part}/not-the-token/", f"/accounts/confirm-email/{other}/{token}/"):
        assert Client().get(bad).status_code == 400
        assert Client().post(bad).status_code == 400
    assert fresh(cast.person).email == "pat@test.example"
    client = Client()
    results = [client.get(f"/accounts/confirm-email/{uuid_part}/wrong/").status_code for _ in range(25)]
    assert results[-1] == 429  # twenty bad links in an hour lock the address, like bad welcome links


def test_a_link_made_before_approval_does_not_work(cast, asked):
    early = email_change_tokens.make_token(asked)  # made while it was still pending
    email_change.decide(cast.dean, asked, True)
    assert Client().get(f"/accounts/confirm-email/{asked.pk}/{early}/").status_code == 400


def test_an_expired_link_fails_and_the_request_expires(cast, approved):
    link = the_link()
    EmailChange.objects.filter(pk=approved.pk).update(link_expires_at=timezone.now() - datetime.timedelta(minutes=1))
    assert Client().post(path_of(link)).status_code == 400
    assert fresh(cast.person).email == "pat@test.example" and fresh_status(approved) == "expired"


def test_the_token_itself_expires_after_three_days(cast, approved, monkeypatch):
    link = the_link()
    monkeypatch.setattr(email_change_tokens, "_now", lambda: datetime.datetime.now() + datetime.timedelta(days=3, minutes=5))
    assert Client().get(path_of(link)).status_code == 400


def test_if_the_new_address_was_taken_meanwhile_the_change_is_refused_and_cancelled(cast, approved, make_user):
    link = the_link()
    make_user(NEW, "student")
    page = Client().post(path_of(link))
    assert page.status_code == 400 and b"cannot be used" in page.content
    assert fresh(cast.person).email == "pat@test.example" and fresh_status(approved) == "cancelled"


def test_cancelling_after_approval_kills_the_link(cast, approved):
    link = the_link()
    account_requests.cancel(cast.person, approved)
    assert Client().post(path_of(link)).status_code == 400
    assert fresh(cast.person).email == "pat@test.example"


def test_the_event_is_published_when_the_email_changes(cast, approved, django_capture_on_commit_callbacks):
    from core import events

    seen = []
    listener = lambda user_id: seen.append(user_id)  # noqa: E731
    events.subscribe("account.email_changed")(listener)
    try:
        with django_capture_on_commit_callbacks(execute=True):
            Client().post(path_of(the_link()))
    finally:
        events._handlers["account.email_changed"].remove(listener)
    assert seen == [cast.person.pk]


def fresh_status(change):
    return EmailChange.objects.get(pk=change.pk).status
