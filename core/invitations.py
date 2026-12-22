"""Sign-in links sent in the background, a few at a time, so a batch of thousands never blocks anyone.

The flow, top to bottom:
1. Someone asks for links for a list of people (`queue_invitations`). Each person who still needs one gets a row in `Invitation`.
2. The scheduled job (`send_job`, run by `manage.py run_jobs` every five minutes) calls `send_queued_invitations`, which sends at most
   `INVITES_PER_RUN` of the waiting rows (200 unless the setting says otherwise).
3. A link that cannot be sent is tried again on a later run, up to `INVITE_MAX_ATTEMPTS` tries, then it is marked failed and the
   office can ask for it again. Nothing is deleted.

Nobody who has already set a password (or has signed in some other way) is ever sent a link, when it is asked for or when it is sent.
`send_queued_invitations` is the one function a worker process can call later; it needs no web request. The email itself is
`core.services.send_invite`, which writes it to the email outbox (core/outbox.py) and never raises for a mail server problem: the worker sends
it and tries again if the mail server refuses it, so "sent" here means "handed to the outbox" and only an error inside the app counts as a
failed try. A person who never receives the email asks for a new link on the sign-in page.
"""
import datetime
import logging
from collections import Counter

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import accounts, audit, roles
from .models import Invitation
from .services import send_invite
from .templatetags.core_tags import fulldate

logger = logging.getLogger("fcb.invitations")


def per_run():
    """How many links one run of the job may send (`INVITES_PER_RUN`, 200 unless changed)."""
    return max(1, int(settings.FCB.get("INVITES_PER_RUN", 200)))


def max_attempts():
    """How many tries a link gets before it is marked failed (`INVITE_MAX_ATTEMPTS`, 3 unless changed)."""
    return max(1, int(settings.FCB.get("INVITE_MAX_ATTEMPTS", 3)))


def has_joined(user):
    """True when the person has set a password or has already signed in some other way. Such a person is never sent a sign-in link."""
    return user.has_usable_password() or user.last_login is not None


def waiting():
    """How many links are waiting to be sent."""
    return Invitation.objects.filter(status="queued").count()


def queue_invitations(users, by=None, source=""):
    """Ask for a sign-in link for each of `users` who still needs one. Returns a dict of counts.

    Inputs: the people, `by` (the signed-in person, or None for the system) and `source`, a short note of why ("Student import of ...").
    A person is left out, and counted, when they have already set a password or signed in ("joined"), when the account is switched off
    ("switched_off"), when a link for them is already waiting ("already_waiting"), or when `by` may not manage that account
    ("not_allowed", the same rule as switching an account off: `core.accounts.can_manage`). The others get a waiting row ("queued").
    Nothing is sent here. Writes one audit entry with the number of links waiting before and after.
    """
    users = roles.preload(users)
    counts = Counter()
    waiting_ids = set(Invitation.objects.filter(status="queued", user_id__in=[u.pk for u in users]).values_list("user_id", flat=True))
    now = timezone.now()
    rows = []
    for user in users:
        if has_joined(user):
            counts["joined"] += 1
        elif not user.is_active:
            counts["switched_off"] += 1
        elif user.pk in waiting_ids:
            counts["already_waiting"] += 1
        elif by is not None and not accounts.can_manage(by, user)[0]:
            counts["not_allowed"] += 1
        else:
            # a microsecond apart, so the people go out in the order they were listed
            rows.append(Invitation(user=user, requested_by=by, requested_at=now + datetime.timedelta(microseconds=len(rows)), source=source[:120]))
            waiting_ids.add(user.pk)
    before = waiting()
    with transaction.atomic():
        Invitation.objects.bulk_create(rows)
        counts["queued"] = len(rows)
        audit.log("create", summary=f"Sign-in links asked for: {len(rows)} of {len(users)} people. {source}".strip(), actor=by,
                  changes=audit.diff({"links_waiting": before}, {"links_waiting": before + len(rows), "left_out": len(users) - len(rows)}))
    return dict(counts)


def _no_longer_needed(user):
    """The plain reason a waiting link should not be sent any more, or "" when it should."""
    if not user.is_active:
        return "The account was switched off."
    if has_joined(user):
        return "The person has already set a password."
    return ""


def send_queued_invitations(limit=None):
    """Send up to `limit` waiting sign-in links (`INVITES_PER_RUN` when not given). Returns a dict of counts.

    The counts are `sent`, `failed` (tries that raised an error), `gave_up` (links marked failed because they used every try),
    `skipped` (people who no longer need a link) and `left` (links still waiting). Each row is handled in its own transaction and is
    locked while it is sent, so two workers running together never send the same link twice (on PostgreSQL; the database ignores
    the lock on SQLite, which has one writer anyway). The oldest, least-tried links go first, so a failing one does not hold up the
    rest. Writes one audit entry for the run when it did anything. Safe to call from a worker: it needs no request.
    """
    limit = per_run() if limit is None else max(0, int(limit))
    counts = Counter(sent=0, failed=0, gave_up=0, skipped=0)
    handled = 0
    before = waiting()
    ids = Invitation.objects.filter(status="queued").order_by("attempts", "requested_at").values_list("pk", flat=True)
    for pk in list(ids[: limit * 2 + 50]):  # a margin, because people who no longer need a link use no slot
        if handled >= limit:
            break
        with transaction.atomic():
            row = Invitation.objects.select_for_update(skip_locked=True, of=("self",)).select_related("user").filter(pk=pk, status="queued").first()
            if row is None:
                continue
            reason = _no_longer_needed(row.user)
            if reason:
                row.status, row.last_error = "skipped", reason
                row.save(update_fields=["status", "last_error", "updated_at"])
                counts["skipped"] += 1
                continue
            handled += 1
            row.attempts += 1
            try:
                with transaction.atomic():  # a savepoint: anything the email step wrote is undone if it fails
                    send_invite(row.user)
            except Exception as error:  # noqa: BLE001 - any failure of one email must not stop the rest of the run
                logger.exception("Sign-in link for account #%s could not be sent", row.user_id)  # the account number, never the address
                row.last_error = f"{type(error).__name__}: {error}"[:255]
                counts["failed"] += 1
                if row.attempts >= max_attempts():
                    row.status = "failed"
                    counts["gave_up"] += 1
            else:
                row.status, row.sent_at, row.last_error = "sent", timezone.now(), ""
                counts["sent"] += 1
            row.save(update_fields=["status", "sent_at", "attempts", "last_error", "updated_at"])
    counts["left"] = waiting()
    if handled or counts["skipped"]:
        audit.log("update", summary=f"Sign-in links sent: {counts['sent']} sent, {counts['failed']} failed, {counts['skipped']} not needed, "
                                    f"{counts['left']} still waiting", changes=audit.diff({"links_waiting": before}, {"links_waiting": counts["left"]}))
    return dict(counts)


def send_job():
    """Scheduled job (every run of `run_jobs`): send the next batch of waiting sign-in links. Returns a short text for the job log."""
    result = send_queued_invitations()
    return f"{result['sent']} sent, {result['failed']} failed, {result['skipped']} not needed, {result['left']} waiting"


# --- who is invited, sent, failed or already in ------------------------------------------------------------------

STATUS_LABELS = {
    "joined": "Has set a password",
    "queued": "Link waiting to be sent",
    "sent": "Link sent",
    "failed": "Link could not be sent",
    "none": "No link yet",
}


STATUS_TONES = {"joined": "good", "sent": "info", "queued": "warn", "failed": "bad", "none": "neutral"}  # the chip colour of each code


def statuses(users):
    """{user id: (code, label)} for each person: "joined", "queued", "sent", "failed" or "none". Two queries, whatever the number of people.

    The code follows the latest request for that person; a person who has set a password or signed in is "joined" whatever was sent."""
    users = list(users)
    latest = {}
    ids = [u.pk for u in users]
    for start in range(0, len(ids), 500):
        for row in Invitation.objects.filter(user_id__in=ids[start:start + 500]).exclude(status="skipped").order_by("requested_at"):
            latest[row.user_id] = row.status  # the loop runs oldest first, so the newest request is the one left
    found = {}
    for user in users:
        code = "joined" if has_joined(user) else latest.get(user.pk, "none")
        found[user.pk] = (code, STATUS_LABELS[code])
    return found


def summary(users):
    """{code: how many people} over `statuses(users)`, with every code present, for the "invited, sent, failed, in" line of a page."""
    counts = {code: 0 for code in STATUS_LABELS}
    for code, _ in statuses(users).values():
        counts[code] += 1
    return counts


def status_of(user):
    """The (code, label, detail) of one person for their page. The detail is a sentence with the date or the reason, or empty."""
    code, label = statuses([user])[user.pk]
    row = user.invitations.exclude(status="skipped").order_by("-requested_at").first()
    detail = ""
    if code == "joined":
        detail = f"Last signed in on {fulldate(user.last_login)}." if user.last_login else ""
    elif row is not None and code == "sent":
        detail = f"Sent on {fulldate(row.sent_at)}."
    elif row is not None and code == "queued":
        detail = f"Asked for on {fulldate(row.requested_at)}."
    elif row is not None and code == "failed":
        detail = f"Tried {row.attempts} times. {row.last_error}".strip()
    return code, label, detail
