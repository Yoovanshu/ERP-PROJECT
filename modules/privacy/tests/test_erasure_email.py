"""The erasure reply is sent to the address the person had, and then that address and the words are gone from the outbox: an erasure leaves the real address nowhere."""
import pytest
from django.core import mail

from core import outbox, personal_data
from core.models import OutgoingEmail, User
from modules.privacy import rights

NOTE = "Your data was anonymised. Your academic record is kept."


def ask(user):
    return rights.open_request(user, "erasure", "Please erase my data, I am leaving")


def rows_holding(address):
    return OutgoingEmail.objects.filter(to_address__iexact=address).count()


def test_after_the_reply_is_sent_the_real_address_and_the_words_are_gone_from_every_outbox_row(student, officer, dean, notice, django_capture_on_commit_callbacks):
    address = student.user.email
    request = ask(student.user)
    with django_capture_on_commit_callbacks(execute=True):
        rights.approve_erasure(request, officer, NOTE)
    assert mail.outbox and mail.outbox[-1].to == [address] and NOTE in mail.outbox[-1].body  # the person did get the reply
    assert rows_holding(address) == 0
    person = User.objects.get(pk=student.user.pk)
    assert personal_data.is_anonymised(person)
    for row in OutgoingEmail.objects.filter(user=person):
        assert row.to_address.endswith("@" + personal_data.STAND_IN_DOMAIN)
        assert address not in f"{row.subject} {row.body} {row.html} {row.last_error}" and NOTE not in row.body
    reply = OutgoingEmail.objects.get(user=person, status="sent", sent_at__isnull=False, subject__startswith="Text removed")
    assert reply.sent_at is not None  # the row stays as the record that the email went out


def test_with_a_worker_the_address_is_replaced_when_the_worker_sends_it_not_before(student, officer, dean, notice, settings, django_capture_on_commit_callbacks):
    settings.FCB_ASYNC_TASKS = True
    address = student.user.email
    request = ask(student.user)
    with django_capture_on_commit_callbacks(execute=True):
        rights.approve_erasure(request, officer, NOTE)
    waiting = OutgoingEmail.objects.get(status="queued", to_address=address)  # still to be sent, so it still needs the address
    assert mail.outbox == [] and waiting.user_id == student.user.pk
    assert outbox.send_batch()["sent"] == 1
    assert mail.outbox[-1].to == [address]
    assert rows_holding(address) == 0


@pytest.mark.parametrize("backend", ["core.tests.outbox_backends.FailingBackend"])
def test_a_reply_that_could_not_be_sent_after_every_try_does_not_keep_the_address_either(student, officer, dean, notice, settings, backend, django_capture_on_commit_callbacks):
    settings.FCB_ASYNC_TASKS = True
    settings.EMAIL_BACKEND = backend
    settings.FCB = {**settings.FCB, "EMAIL_MAX_ATTEMPTS": 1}
    address = student.user.email
    request = ask(student.user)
    with django_capture_on_commit_callbacks(execute=True):
        rights.approve_erasure(request, officer, NOTE)
    assert outbox.send_batch()["gave_up"] == 1
    assert rows_holding(address) == 0
    assert OutgoingEmail.objects.filter(user_id=student.user.pk, status="failed").exists()


def test_an_ordinary_email_keeps_its_address_and_words_after_it_is_sent(student, notice):
    row = outbox.queue_email(student.user.email, "Your request", "It is done.", user=student.user)
    row.refresh_from_db()
    assert row.status == "sent" and row.to_address == student.user.email and row.subject == "Your request" and row.body == "It is done."
