"""Sign-in links sent in the background: the queue, the limit per run, retries with a cap, and nobody who already has a password."""
import pytest
from django.core import mail
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from core import invitations
from core.models import AuditEvent, Invitation, User


@pytest.fixture
def newcomers(db):
    """Eight people with an account and no password yet (what an import creates)."""
    return [User.objects.create_user(email=f"new{n}@students.example", first_name=f"New{n}") for n in range(8)]


def boom(user):
    raise RuntimeError("mail server down")


@pytest.fixture
def per_run(settings):
    def _set(number, attempts=3):
        settings.FCB = {**settings.FCB, "INVITES_PER_RUN": number, "INVITE_MAX_ATTEMPTS": attempts}

    return _set


def status_counts():
    counts = {}
    for row in Invitation.objects.all():
        counts[row.status] = counts.get(row.status, 0) + 1
    return counts


# --- asking for links ------------------------------------------------------------------------------------

def test_asking_for_links_queues_one_row_per_person_and_sends_nothing(newcomers, office):
    result = invitations.queue_invitations(newcomers, office, source="Test import")
    assert result["queued"] == 8
    assert status_counts() == {"queued": 8}
    assert not mail.outbox
    row = Invitation.objects.first()
    assert row.requested_by == office and row.source == "Test import" and row.attempts == 0 and row.sent_at is None


def test_asking_for_links_is_audited_with_before_and_after(newcomers, office):
    invitations.queue_invitations(newcomers[:3], office, source="Test import")
    event = AuditEvent.objects.filter(summary__startswith="Sign-in links asked for").latest("at")
    assert event.actor == office
    assert event.changes["before"] == {"links_waiting": 0} and event.changes["after"]["links_waiting"] == 3


def test_someone_who_has_set_a_password_or_signed_in_is_never_asked_for(newcomers, office, make_user):
    with_password = make_user("has-password@students.example", "student")
    newcomers[0].last_login = timezone.now()  # signed in some other way, with no password
    newcomers[0].save(update_fields=["last_login"])
    result = invitations.queue_invitations([with_password, newcomers[0], newcomers[1]], office)
    assert result["queued"] == 1 and result["joined"] == 2
    assert list(Invitation.objects.values_list("user__email", flat=True)) == [newcomers[1].email]


def test_a_switched_off_account_and_a_link_already_waiting_are_left_out(newcomers, office):
    newcomers[0].is_active = False
    newcomers[0].save(update_fields=["is_active"])
    first = invitations.queue_invitations(newcomers[:3], office)
    again = invitations.queue_invitations(newcomers[:3], office)
    assert first["queued"] == 2 and first["switched_off"] == 1
    assert again["queued"] == 0 and again["already_waiting"] == 2
    assert Invitation.objects.count() == 2


def test_office_staff_cannot_ask_for_a_link_for_an_account_they_may_not_manage(office, make_user):
    dean = User.objects.create_user(email="dean-no-password@example.org", first_name="Dara")
    dean.role_assignments.create(role_id="dean")
    result = invitations.queue_invitations([dean], office)
    assert result["queued"] == 0 and result["not_allowed"] == 1
    assert invitations.queue_invitations([dean], None)["queued"] == 1  # the system is not limited


def test_asking_again_after_a_failure_queues_a_fresh_link(newcomers, office, monkeypatch, per_run):
    per_run(10, attempts=1)
    monkeypatch.setattr(invitations, "send_invite", boom)
    invitations.queue_invitations(newcomers[:1], office)
    invitations.send_queued_invitations()
    assert status_counts() == {"failed": 1}
    assert invitations.queue_invitations(newcomers[:1], office)["queued"] == 1
    assert status_counts() == {"failed": 1, "queued": 1}


# --- the job: a few at a time ----------------------------------------------------------------------------

def test_one_run_sends_at_most_the_limit_and_the_rest_go_out_on_later_runs(newcomers, office, per_run):
    per_run(3)
    invitations.queue_invitations(newcomers, office)
    first = invitations.send_queued_invitations()
    assert first["sent"] == 3 and first["left"] == 5 and len(mail.outbox) == 3
    assert invitations.send_queued_invitations()["sent"] == 3
    last = invitations.send_queued_invitations()
    assert last["sent"] == 2 and last["left"] == 0 and len(mail.outbox) == 8
    assert status_counts() == {"sent": 8}
    assert sorted(m.to[0] for m in mail.outbox) == sorted(u.email for u in newcomers)
    assert invitations.send_queued_invitations()["sent"] == 0


def test_a_limit_can_be_given_to_the_function_for_a_worker(newcomers, office, per_run):
    per_run(200)
    invitations.queue_invitations(newcomers, office)
    assert invitations.send_queued_invitations(limit=2)["sent"] == 2
    assert len(mail.outbox) == 2


def test_the_default_limit_is_two_hundred(settings):
    assert settings.FCB["INVITES_PER_RUN"] == 200 and invitations.per_run() == 200


def test_a_failed_send_is_tried_again_and_given_up_after_the_cap(newcomers, office, monkeypatch, per_run):
    per_run(10, attempts=3)
    sent_to = []

    def flaky(user):
        if user.email == newcomers[0].email:
            raise RuntimeError("mailbox is full")
        sent_to.append(user.email)
        return "link"

    monkeypatch.setattr(invitations, "send_invite", flaky)
    invitations.queue_invitations(newcomers[:3], office)
    first = invitations.send_queued_invitations()
    assert first["sent"] == 2 and first["failed"] == 1 and first["gave_up"] == 0  # the failure does not stop the others
    bad = Invitation.objects.get(user=newcomers[0])
    assert bad.status == "queued" and bad.attempts == 1 and "mailbox is full" in bad.last_error
    invitations.send_queued_invitations()
    last = invitations.send_queued_invitations()
    bad.refresh_from_db()
    assert last["gave_up"] == 1 and bad.status == "failed" and bad.attempts == 3
    assert invitations.send_queued_invitations()["failed"] == 0  # a failed link is not tried again by itself
    assert sorted(sent_to) == sorted([newcomers[1].email, newcomers[2].email])


def test_a_failing_link_does_not_hold_up_fresh_ones(newcomers, office, monkeypatch, per_run):
    per_run(2, attempts=5)
    def first_one_fails(user):
        if user.email == newcomers[0].email:
            raise RuntimeError("no")
        return "link"

    monkeypatch.setattr(invitations, "send_invite", first_one_fails)
    invitations.queue_invitations(newcomers, office)
    invitations.send_queued_invitations()  # tries the oldest (it fails) and the next one
    result = invitations.send_queued_invitations()  # the least tried go first, so the failing one waits
    assert result["failed"] == 0 and result["sent"] == 2


def test_nobody_who_set_a_password_after_the_link_was_asked_for_is_emailed(newcomers, office, per_run):
    per_run(10)
    invitations.queue_invitations(newcomers[:3], office)
    newcomers[0].set_password("a-chosen-password-1")
    newcomers[0].save()
    result = invitations.send_queued_invitations()
    assert result["sent"] == 2 and result["skipped"] == 1
    assert newcomers[0].email not in [m.to[0] for m in mail.outbox]
    skipped = Invitation.objects.get(user=newcomers[0])
    assert skipped.status == "skipped" and "already set a password" in skipped.last_error


def test_nobody_whose_account_was_switched_off_is_emailed(newcomers, office, per_run):
    per_run(10)
    invitations.queue_invitations(newcomers[:2], office)
    newcomers[1].is_active = False
    newcomers[1].save(update_fields=["is_active"])
    result = invitations.send_queued_invitations()
    assert result["sent"] == 1 and result["skipped"] == 1
    assert [m.to[0] for m in mail.outbox] == [newcomers[0].email]


def test_a_run_that_sends_writes_one_audit_entry_and_an_empty_run_writes_none(newcomers, office, per_run):
    per_run(2)
    invitations.send_queued_invitations()
    assert not AuditEvent.objects.filter(summary__startswith="Sign-in links sent").exists()
    invitations.queue_invitations(newcomers, office)
    invitations.send_queued_invitations()
    event = AuditEvent.objects.get(summary__startswith="Sign-in links sent")
    assert event.actor is None and event.changes["before"] == {"links_waiting": 8} and event.changes["after"] == {"links_waiting": 6}


def test_run_jobs_sends_the_next_batch(newcomers, office, per_run, capsys):
    per_run(4)
    invitations.queue_invitations(newcomers, office)
    call_command("run_jobs")
    assert "core.send_job: 4 sent, 0 failed, 0 not needed, 4 waiting" in capsys.readouterr().out
    assert len(mail.outbox) == 4


# --- who is invited, sent, failed or already in ----------------------------------------------------------------

def test_the_status_of_each_person(newcomers, office, make_user, per_run):
    per_run(10, attempts=1)
    joined = make_user("joined@students.example", "student")
    invitations.queue_invitations(newcomers[:4], office)
    invitations.send_queued_invitations(limit=1)  # newcomers[0] is sent
    Invitation.objects.filter(user=newcomers[1]).update(status="failed", attempts=1, last_error="Boom")
    people = [joined, *newcomers[:5]]
    found = invitations.statuses(people)
    codes = {user.email: found[user.pk][0] for user in people}
    assert codes == {joined.email: "joined", newcomers[0].email: "sent", newcomers[1].email: "failed", newcomers[2].email: "queued",
                     newcomers[3].email: "queued", newcomers[4].email: "none"}
    assert invitations.summary(people) == {"joined": 1, "queued": 2, "sent": 1, "failed": 1, "none": 1}
    code, label, detail = invitations.status_of(newcomers[1])
    assert code == "failed" and "Boom" in detail and label


def test_the_person_page_shows_the_link_status(client, newcomers, office):
    invitations.queue_invitations(newcomers[:1], office)
    client.force_login(office)
    html = client.get(reverse("core:settings_person", args=[newcomers[0].pk])).content.decode()
    assert "Link waiting to be sent" in html and "Sign-in link" in html
    invitations.send_queued_invitations()
    assert "Link sent" in client.get(reverse("core:settings_person", args=[newcomers[0].pk])).content.decode()
