"""The three places that log a failure for one person name the account number, never the email address (a log line outlives the account)."""
import datetime
import logging

import pytest
from django.utils import timezone

from core import invitations, lifecycle
from core.models import Invitation, Offboarding, User
from modules.people import graduates
from modules.people.tests.test_graduates import days, finished  # noqa: F401  (the batch of two graduates these tests share)


def boom(*args, **kwargs):
    raise RuntimeError("something broke")


def logged(caplog):
    return [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR]


def test_a_sign_in_link_that_could_not_be_sent_is_logged_by_account_number(db, monkeypatch, caplog, office):
    person = User.objects.create_user(email="new.person@students.example", first_name="New")
    monkeypatch.setattr(invitations, "send_invite", boom)
    invitations.queue_invitations([person], office)
    with caplog.at_level(logging.ERROR):
        invitations.send_queued_invitations()
    messages = logged(caplog)
    assert messages and all("new.person@students.example" not in text and f"#{person.pk}" in text for text in messages)
    assert Invitation.objects.get(user=person).attempts == 1  # the failure was handled as before


def test_a_scheduled_leaving_that_failed_is_logged_by_account_number(db, monkeypatch, caplog, make_user, office):
    person = make_user("leaving.person@test.example", "faculty")
    Offboarding.objects.create(user=person, by=office, reason="Left", leaving_on=timezone.localdate() - datetime.timedelta(days=1))
    monkeypatch.setattr(lifecycle, "complete", boom)
    with caplog.at_level(logging.ERROR):
        assert lifecycle.run_due_offboardings() == "0 done, 1 could not be done"
    messages = logged(caplog)
    assert messages and all("leaving.person@test.example" not in text and f"#{person.pk}" in text for text in messages)


def test_a_graduate_clean_up_that_failed_is_logged_by_account_number(finished, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(lifecycle, "offboard", boom)
    with caplog.at_level(logging.ERROR):
        counts = graduates.run(today=days(76))
    assert counts["problems"] == 2
    messages = logged(caplog)
    assert messages and len(messages) == 2
    for student in finished:
        assert all(student.email not in text for text in messages)
        assert any(f"#{student.user_id}" in text for text in messages)
