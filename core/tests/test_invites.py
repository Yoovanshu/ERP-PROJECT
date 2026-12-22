"""The sign-in link a new person gets: its own kind of token, only the newest works, it works once, it expires, and it never opens
the account of someone who already has a password."""
import datetime

import pytest
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core import services
from core.models import AuditEvent, User
from core.tokens import invite_tokens

from .account_cast import fresh, path_of

NEW_PASSWORD = "A-long-new-password-2026"


@pytest.fixture
def newcomer(db):
    """An account with no password yet, as the office creates it."""
    return User.objects.create_user(email="new@test.example", first_name="Nia")


def uid_of(user):
    return urlsafe_base64_encode(force_bytes(user.pk))


def choose_password(client, link):
    return client.post(path_of(link), {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})


# --- the two kinds of token never mix ------------------------------------------------------------------

def test_a_password_reset_link_is_refused_as_a_welcome_link(client, newcomer):
    token = default_token_generator.make_token(newcomer)
    response = client.get(f"/accounts/welcome/{uid_of(newcomer)}/{token}/")
    assert response.status_code == 400 and b"does not work" in response.content


def test_a_welcome_link_is_refused_as_a_password_reset_link(client, newcomer):
    token = invite_tokens.make_token(newcomer)
    response = client.get(f"/accounts/password-reset/{uid_of(newcomer)}/{token}/")
    assert response.context["validlink"] is False
    assert not fresh(newcomer).has_usable_password()


def test_the_two_token_kinds_sign_differently(newcomer):
    assert invite_tokens.key_salt != default_token_generator.key_salt
    assert invite_tokens.make_token(newcomer).split("-")[1] != default_token_generator.make_token(newcomer).split("-")[1]


# --- only the newest link works ------------------------------------------------------------------------

def test_sending_again_makes_the_older_link_stop_working(client, newcomer):
    first = services.send_invite(newcomer)
    second = services.send_invite(newcomer)
    assert fresh(newcomer).invite_version == 2
    assert client.get(path_of(first)).status_code == 400
    assert client.get(path_of(second)).status_code == 200


def test_the_email_says_the_link_works_once_for_seven_days_and_only_the_newest_works(newcomer):
    services.send_invite(newcomer)
    body = mail.outbox[-1].body
    assert "works once, for 7 days, and only the newest link" in body and mail.outbox[-1].to == [newcomer.email]


def test_the_number_of_days_is_a_setting(client, newcomer, settings, monkeypatch):
    settings.INVITE_LINK_DAYS = 2
    link = services.send_invite(newcomer)
    soon = datetime.datetime.now() + datetime.timedelta(days=1, hours=23)
    later = datetime.datetime.now() + datetime.timedelta(days=2, hours=1)
    monkeypatch.setattr(invite_tokens, "_now", lambda: soon)
    assert client.get(path_of(link)).status_code == 200
    monkeypatch.setattr(invite_tokens, "_now", lambda: later)
    assert client.get(path_of(link)).status_code == 400


# --- it works once, and it expires ----------------------------------------------------------------------

def test_the_link_works_once(client, newcomer):
    link = services.send_invite(newcomer)
    assert choose_password(client, link).status_code == 302
    assert fresh(newcomer).check_password(NEW_PASSWORD)
    other = client.__class__()
    assert other.get(path_of(link)).status_code == 400  # the password changed, so the same link no longer matches
    assert other.post(path_of(link), {"new_password1": "Another-password-2026", "new_password2": "Another-password-2026"}).status_code == 400
    assert fresh(newcomer).check_password(NEW_PASSWORD)


def test_an_expired_link_is_refused(client, newcomer, monkeypatch):
    link = services.send_invite(newcomer)
    monkeypatch.setattr(invite_tokens, "_now", lambda: datetime.datetime.now() + datetime.timedelta(days=7, minutes=5))
    assert client.get(path_of(link)).status_code == 400
    assert choose_password(client, link).status_code == 400
    assert not fresh(newcomer).has_usable_password()


def test_a_link_for_an_account_that_already_has_a_password_gets_a_plain_page_and_changes_nothing(client, make_user):
    active = make_user("old@test.example", "student")
    link = services.send_invite(active)
    page = client.get(path_of(link))
    assert page.status_code == 200 and b"This account is already set up" in page.content and b"Forgot your password" in page.content
    posted = choose_password(client, link)
    assert posted.status_code == 200 and b"already set up" in posted.content
    assert fresh(active).check_password("fcb-test-2026") and not fresh(active).check_password(NEW_PASSWORD)
    assert "_auth_user_id" not in client.session


def test_a_link_that_does_not_exist_for_anyone_looks_the_same_as_a_dead_one(client, newcomer):
    page = client.get(f"/accounts/welcome/{uid_of(newcomer)}/not-a-real-token/")
    gone = client.get("/accounts/welcome/Mjk5OTk/not-a-real-token/")
    assert page.status_code == gone.status_code == 400
    assert b"This link does not work" in page.content and b"This link does not work" in gone.content


# --- the audit log ----------------------------------------------------------------------------------------

def test_sending_and_using_a_link_are_audited_and_the_token_is_never_written(client, newcomer, make_user):
    office = make_user("clerk@test.example", "office_staff")
    link = services.send_invite(newcomer, by=office)
    token = path_of(link).rstrip("/").rsplit("/", 1)[1]
    assert choose_password(client, link).status_code == 302
    rows = list(AuditEvent.objects.filter(object_type="core.User", object_id=str(newcomer.pk)).order_by("id"))
    sent = next(row for row in rows if row.summary.startswith("Sign-in link sent"))
    used = next(row for row in rows if row.summary.startswith("Sign-in link used"))
    assert sent.actor == office and sent.changes == {"before": {"invite_version": 0}, "after": {"invite_version": 1}}
    assert used.actor == newcomer
    assert "n***@test.example" in sent.summary and "new@test.example" not in sent.summary
    assert all(token not in f"{row.summary}{row.changes}" for row in AuditEvent.objects.all())


def test_the_office_resend_button_raises_the_version_and_is_audited_once(client, newcomer, make_user):
    from core import accounts

    office = make_user("clerk@test.example", "office_staff")
    accounts.resend_link(office, newcomer)
    assert fresh(newcomer).invite_version == 1
    assert AuditEvent.objects.filter(object_id=str(newcomer.pk), summary__startswith="Sign-in link sent").count() == 1


def test_a_switched_off_account_cannot_use_its_link(client, newcomer):
    link = services.send_invite(newcomer)
    User.objects.filter(pk=newcomer.pk).update(is_active=False)  # the person left before opening the link
    assert client.get(path_of(link)).status_code == 400
    assert choose_password(client, link).status_code == 400
    assert not fresh(newcomer).has_usable_password()
