"""The outbox: emails are written to the database, then sent by the worker with retries, and nothing is lost or deleted."""
import datetime
import re

import pytest
from django.core import mail
from django.utils import timezone

from core import notify, outbox
from core.models import OutgoingEmail
from core.tests.test_leases import PostgresOnly  # noqa: F401  (the marker is shared)

FAILING = "core.tests.outbox_backends.FailingBackend"
PICKY = "core.tests.outbox_backends.RefusesBadAddresses"


@pytest.fixture
def worker_mode(settings):
    """The way production runs: queueing only writes a row; nothing is sent until the worker looks."""
    settings.FCB_ASYNC_TASKS = True


def fcb(settings, **changes):
    settings.FCB = {**settings.FCB, **changes}


def make_rows(count, prefix="person"):
    return [outbox.queue_email(f"{prefix}{n}@test.example", f"Subject {n}", f"Body {n}") for n in range(count)]


# --- queueing ----------------------------------------------------------------------------------------------------

def test_with_a_worker_queueing_writes_a_waiting_row_and_sends_nothing(worker_mode, db):
    row = outbox.queue_email("amit@test.example", "Your request", "It is done.", html="<p>It is <b>done</b>.</p>")
    row.refresh_from_db()
    assert (row.status, row.attempts, row.sent_at, row.last_error) == ("queued", 0, None, "")
    assert (row.to_address, row.subject, row.body, row.html) == ("amit@test.example", "Your request", "It is done.", "<p>It is <b>done</b>.</p>")
    assert mail.outbox == [] and outbox.waiting() == 1


def test_without_a_worker_the_message_goes_out_at_once_and_the_row_records_it(db):
    row = outbox.queue_email("amit@test.example", "Your request", "It is done.")
    row.refresh_from_db()
    assert row.status == "sent" and row.sent_at and row.attempts == 1
    assert [(m.to, m.subject, m.body) for m in mail.outbox] == [(["amit@test.example"], "Your request", "It is done.")]


def test_the_account_with_that_address_is_linked_so_anonymising_the_person_reaches_the_email(worker_mode, person):
    row = outbox.queue_email(person.email, "Hello", "Text")
    other = outbox.queue_email("nobody@test.example", "Hello", "Text")
    unlinked = outbox.queue_email(person.email, "Hello", "Text", match_user=False)
    assert row.user_id == person.pk and other.user_id is None and unlinked.user_id is None
    assert outbox.queue_email("x@test.example", "Hello", "Text", user=person).user_id == person.pk


def test_a_list_of_addresses_gets_one_row_and_one_message_each_so_nobody_sees_who_else_was_written_to(db):
    outbox.queue_email(["a@test.example", "b@test.example"], "Notice", "Text")
    assert OutgoingEmail.objects.count() == 2
    assert sorted(m.to[0] for m in mail.outbox) == ["a@test.example", "b@test.example"] and all(len(m.to) == 1 for m in mail.outbox)


def test_queueing_never_fails_the_caller_unless_it_asks_to_know(worker_mode, db, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise RuntimeError("the table is gone")

    monkeypatch.setattr(OutgoingEmail.objects, "bulk_create", broken)
    assert outbox.queue_email("amit@test.example", "S", "B") is None
    assert "could not be queued" in caplog.text
    with pytest.raises(RuntimeError):
        outbox.queue_email("amit@test.example", "S", "B", fail_silently=False)


def test_a_long_subject_is_cut_and_line_breaks_in_it_are_removed(worker_mode, db):
    row = outbox.queue_email("amit@test.example", "Line one\nBcc: someone@else.example " + "x" * 400, "Body")
    assert "\n" not in row.subject and len(row.subject) == 300


def test_notify_with_email_queues_one_row_per_person_in_one_write_whatever_the_number(worker_mode, db, django_assert_max_num_queries, make_user):
    people = [make_user(f"n{n}@test.example", "student") for n in range(60)]
    with django_assert_max_num_queries(6):  # notifications, the account lookup (none: the people are given) and the outbox rows
        notify.notify(people, "Fees due", "Pay by Friday.", link="/portal/fees/", email=True)
    assert OutgoingEmail.objects.count() == 60 and not mail.outbox
    row = OutgoingEmail.objects.first()
    assert row.subject == "Fees due" and "Pay by Friday." in row.body and row.body.endswith("/portal/fees/") and row.user_id is not None


# --- sending -----------------------------------------------------------------------------------------------------

def test_the_worker_sends_the_oldest_first_up_to_the_batch_size_and_marks_them_sent(worker_mode, db, settings):
    make_rows(5)
    fcb(settings, EMAIL_BATCH=3)
    assert outbox.send_batch() == {"sent": 3}
    assert [m.to[0] for m in mail.outbox] == ["person0@test.example", "person1@test.example", "person2@test.example"]
    assert OutgoingEmail.objects.filter(status="sent").count() == 3 and outbox.waiting() == 2
    assert outbox.send_batch() == {"sent": 2} and outbox.waiting() == 0
    assert outbox.send_batch() == {}  # nothing waiting is not an error


def test_an_html_message_goes_out_with_both_the_text_and_the_page(worker_mode, db):
    outbox.queue_email("amit@test.example", "S", "plain words", html="<p>rich words</p>")
    outbox.send_batch()
    [sent] = mail.outbox
    assert sent.body == "plain words" and sent.alternatives == [("<p>rich words</p>", "text/html")]


def test_a_sent_row_is_never_sent_again(worker_mode, db):
    row = outbox.queue_email("amit@test.example", "S", "B")
    outbox.send_batch()
    assert outbox.process(row.pk) is None and outbox.send_batch() == {} and len(mail.outbox) == 1


def test_a_failed_try_waits_and_tries_again_later_and_the_reason_is_kept(worker_mode, db, settings):
    row = outbox.queue_email("amit@test.example", "S", "B")
    settings.EMAIL_BACKEND = FAILING
    assert outbox.send_batch() == {"failed": 1}
    row.refresh_from_db()
    assert row.status == "queued" and row.attempts == 1 and "ConnectionRefusedError" in row.last_error
    assert row.next_attempt_at > timezone.now() + datetime.timedelta(seconds=30)  # not before a minute has passed
    assert outbox.send_batch() == {}  # not due yet: left alone
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    OutgoingEmail.objects.filter(pk=row.pk).update(next_attempt_at=timezone.now() - datetime.timedelta(seconds=1))  # the minute has passed
    assert outbox.send_batch() == {"sent": 1}
    row.refresh_from_db()
    assert row.status == "sent" and row.attempts == 2 and row.last_error == "" and len(mail.outbox) == 1


def test_the_wait_grows_with_every_failure(worker_mode, db, settings):
    row = outbox.queue_email("amit@test.example", "S", "B")
    settings.EMAIL_BACKEND = FAILING
    start = timezone.now()
    waits = []
    for _ in range(4):
        OutgoingEmail.objects.filter(pk=row.pk).update(next_attempt_at=start)
        outbox.process(row.pk, now=start)
        row.refresh_from_db()
        waits.append(round((row.next_attempt_at - start).total_seconds() / 60))
    assert waits == [1, 5, 30, 120]


def test_after_the_cap_the_row_is_marked_failed_and_kept_for_good(worker_mode, db, settings):
    fcb(settings, EMAIL_MAX_ATTEMPTS=3)
    row = outbox.queue_email("amit@test.example", "S", "B")
    settings.EMAIL_BACKEND = FAILING
    results = []
    for _ in range(5):
        OutgoingEmail.objects.filter(pk=row.pk, status="queued").update(next_attempt_at=timezone.now() - datetime.timedelta(seconds=1))
        results.append(outbox.process(row.pk))
    assert results == ["failed", "failed", "gave_up", None, None]
    row.refresh_from_db()
    assert row.status == "failed" and row.attempts == 3 and "refused" in row.last_error
    assert OutgoingEmail.objects.filter(pk=row.pk).exists() and outbox.send_batch() == {}


def test_one_refused_address_does_not_stop_the_others(worker_mode, db, settings):
    outbox.queue_email("good1@test.example", "S", "B")
    outbox.queue_email("bad@test.example", "S", "B")
    outbox.queue_email("good2@test.example", "S", "B")
    settings.EMAIL_BACKEND = PICKY
    assert outbox.send_batch() == {"sent": 2, "failed": 1}
    assert sorted(m.to[0] for m in mail.outbox) == ["good1@test.example", "good2@test.example"]


def test_a_mail_server_that_is_down_stops_the_batch_after_three_failures_in_a_row(worker_mode, db, settings):
    make_rows(8)
    settings.EMAIL_BACKEND = FAILING
    assert outbox.send_batch() == {"failed": 3}
    assert OutgoingEmail.objects.filter(attempts=0).count() == 5  # the rest were not even tried: they wait for the next pass


def test_a_message_to_an_anonymised_address_is_skipped_not_sent(worker_mode, db):
    row = outbox.queue_email("anonymised-3fa9c1d20b7e@anonymised.invalid", "S", "B")
    assert outbox.send_batch() == {"skipped": 1}
    row.refresh_from_db()
    assert row.status == "skipped" and "anonymised" in row.last_error and not mail.outbox


def test_nothing_is_ever_deleted_by_sending(worker_mode, db, settings):
    make_rows(4)
    outbox.send_batch()
    settings.EMAIL_BACKEND = FAILING
    outbox.queue_email("late@test.example", "S", "B")
    outbox.send_batch()
    assert OutgoingEmail.objects.count() == 5


# --- anonymising --------------------------------------------------------------------------------------------------

def test_anonymising_a_person_scrubs_what_was_written_to_them_and_keeps_the_rows(worker_mode, person, officer, settings):
    sent = outbox.queue_email(person.email, "Your sign-in link", "Open https://portal.example/accounts/welcome/abc/def/")
    outbox.send_batch()
    waiting = outbox.queue_email(person.email, "A later notice", "Something else for Pat")
    from core import personal_data

    personal_data.anonymise_person(person, "Rights request SR-1", officer)
    for row in (sent, waiting):
        row.refresh_from_db()
        assert row.to_address.endswith("@anonymised.invalid") and person.email not in row.to_address
        assert row.subject.startswith("Text removed") and row.body.startswith("Text removed") and row.user_id == person.pk
    assert OutgoingEmail.objects.count() == 2
    assert outbox.send_batch() == {"skipped": 1}  # the waiting one is not sent: nobody can receive it
    waiting.refresh_from_db()
    assert waiting.status == "skipped"


# --- every place that sends mail goes through the outbox ---------------------------------------------------------------

def test_no_code_sends_mail_directly_everything_goes_through_the_outbox():
    from pathlib import Path

    from django.conf import settings

    root = Path(settings.BASE_DIR)
    found = []
    for folder in ("core", "modules", "portals", "ui"):
        for path in (root / folder).rglob("*.py"):
            if "tests" in path.parts or path == root / "core" / "outbox.py":
                continue
            text = path.read_text(encoding="utf-8")
            if re.search(r"(?<!def )send_mail\(", text) or "django.core.mail" in text or "EmailMessage(" in text:
                found.append(str(path.relative_to(root)))
    assert not found, "Send mail with core.outbox.queue_email so the worker sends it: " + ", ".join(found)


def test_the_welcome_email_the_password_notice_and_the_reset_email_all_wait_in_the_outbox(worker_mode, person, client):
    from core import services

    services.send_invite(person)
    services.password_changed(person)
    client.post("/accounts/password-reset/", {"email": person.email})
    subjects = sorted(OutgoingEmail.objects.values_list("subject", flat=True))
    assert len(subjects) == 3 and any("account" in s for s in subjects) and any("password was changed" in s for s in subjects)
    reset = OutgoingEmail.objects.get(subject__icontains="reset")
    assert "/accounts/password-reset/" in reset.body and reset.user_id == person.pk and not mail.outbox


def test_the_reset_email_still_goes_out_at_once_without_a_worker(person, client):
    client.post("/accounts/password-reset/", {"email": person.email})
    assert len(mail.outbox) == 1 and "/accounts/password-reset/" in mail.outbox[0].body
    assert OutgoingEmail.objects.get().status == "sent"


# --- an email that carries a one-time link does not keep its words once it is sent --------------------------------------

LINK_MAIL = "Open https://portal.test.example/accounts/welcome/abc/def-123/ to choose your password."


def test_a_sensitive_email_keeps_its_words_while_waiting_and_loses_them_once_sent(worker_mode, db):
    row = outbox.queue_email("amit@test.example", "Your account", LINK_MAIL, html=f"<p>{LINK_MAIL}</p>", sensitive=True)
    plain = outbox.queue_email("amit@test.example", "Your request", "It is done.", html="<p>It is done.</p>")
    row.refresh_from_db()
    assert row.sensitive and row.status == "queued" and row.body == LINK_MAIL and row.html  # waiting: still has to be sent
    assert outbox.send_batch() == {"sent": 2}
    row.refresh_from_db()
    plain.refresh_from_db()
    assert (row.status, row.body, row.html) == ("sent", outbox.SCRUBBED_BODY, "")
    assert outbox.SCRUBBED_BODY == "Body removed after sending (it held a one-time link)."
    assert row.subject == "Your account" and row.to_address == "amit@test.example" and row.sent_at  # the record that it went out stays
    assert (plain.body, plain.html) == ("It is done.", "<p>It is done.</p>") and not plain.sensitive  # an ordinary email is left alone
    sent = {m.subject: m for m in mail.outbox}
    assert sent["Your account"].body == LINK_MAIL and sent["Your account"].alternatives == [(f"<p>{LINK_MAIL}</p>", "text/html")]  # the person got the real words


def test_a_sensitive_email_that_failed_keeps_its_words_for_the_next_try(worker_mode, db, settings):
    row = outbox.queue_email("amit@test.example", "Your account", LINK_MAIL, html="<p>link</p>", sensitive=True)
    settings.EMAIL_BACKEND = FAILING
    assert outbox.send_batch() == {"failed": 1}
    row.refresh_from_db()
    assert row.status == "queued" and row.body == LINK_MAIL and row.html == "<p>link</p>"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    OutgoingEmail.objects.filter(pk=row.pk).update(next_attempt_at=timezone.now() - datetime.timedelta(seconds=1))
    assert outbox.send_batch() == {"sent": 1}
    row.refresh_from_db()
    assert row.body == outbox.SCRUBBED_BODY and mail.outbox[0].body == LINK_MAIL  # the retry sent the real link, then the copy was replaced


def test_without_a_worker_the_sensitive_row_is_replaced_as_soon_as_it_went_out(db):
    row = outbox.queue_email("amit@test.example", "Your account", LINK_MAIL, sensitive=True)
    row.refresh_from_db()
    assert row.status == "sent" and row.body == outbox.SCRUBBED_BODY and mail.outbox[0].body == LINK_MAIL


def test_a_batch_of_mixed_emails_replaces_only_the_sensitive_ones(worker_mode, db):
    outbox.queue_emails([outbox.Mail("a@test.example", "One", "link one", "", None, True), outbox.Mail("b@test.example", "Two", "plain two")])
    outbox.send_batch()
    assert dict(OutgoingEmail.objects.values_list("subject", "body")) == {"One": outbox.SCRUBBED_BODY, "Two": "plain two"}


def test_the_welcome_the_reset_and_the_new_address_confirmation_are_marked_sensitive_and_a_plain_notice_is_not(worker_mode, client, make_user):
    from core import email_change, services
    from core.tests.account_cast import build_cast

    cast = build_cast(make_user)
    services.send_invite(cast.person)
    services.password_changed(cast.person)
    client.post("/accounts/password-reset/", {"email": cast.person.email})
    change = email_change.request_change(cast.person, "pat.new@elsewhere.example", cast.office, "Her old college address stopped working")
    email_change.decide(cast.dean, change, True)
    rows = {row.subject: row for row in OutgoingEmail.objects.all()}
    sensitive = {subject for subject, row in rows.items() if row.sensitive}
    assert sensitive == {"Your FCB Digital Campus account", "Confirm your new FCB Digital Campus sign-in email",
                         next(s for s in rows if "eset" in s and "password" in s.lower())}, sensitive
    assert not rows["Your FCB Digital Campus password was changed"].sensitive  # it holds no link
    assert not [row for row in rows.values() if row.sensitive and row.status != "queued"]
    outbox.send_batch(limit=100)
    after = {row.subject: row for row in OutgoingEmail.objects.all()}
    for subject, row in after.items():
        assert (row.body == outbox.SCRUBBED_BODY) == (subject in sensitive), subject
    assert "/accounts/confirm-email/" in next(m.body for m in mail.outbox if m.to == ["pat.new@elsewhere.example"])  # the real mail still carried the link


# --- PostgreSQL: two workers never send the same message ---------------------------------------------------------------

@PostgresOnly
@pytest.mark.django_db(transaction=True)
def test_two_workers_running_together_never_send_the_same_message(worker_mode):
    import threading

    from django.db import connections

    make_rows(40)
    results, errors = [], []

    def work():
        try:
            results.append(outbox.send_batch(limit=40))
        except Exception as error:  # noqa: BLE001
            errors.append(repr(error))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=work) for _ in range(4)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    assert not errors
    assert len(mail.outbox) == 40 and len({m.to[0] for m in mail.outbox}) == 40
    assert OutgoingEmail.objects.filter(status="sent", attempts=1).count() == 40
