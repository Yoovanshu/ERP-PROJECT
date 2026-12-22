"""The outbox: every email the site sends is first written to the database, then sent by the worker.

Why. Sending mail inside a request makes the person wait for the mail server, and a slow or broken mail server then slows or breaks the page.
With 15,000 people on the site a notice to a whole batch would hold a web process for minutes. So a place that wants to send mail calls
`queue_email` (one) or `queue_emails` (many) and goes on. The worker (`manage.py run_worker`, the `worker` container) sends what is waiting,
a few dozen at a time, and tries again later when the mail server refuses or does not answer.

The flow, top to bottom:
1. `queue_email(...)` writes an `OutgoingEmail` row with status "queued". It never raises for the caller unless asked to (`fail_silently=False`):
   a failure to queue is logged, and the request that asked goes on, which is what `send_mail(fail_silently=True)` did before.
2. The worker calls `send_batch()`. Each message is locked (`select_for_update(skip_locked=True)`, so two workers never take the same one) and sent
   inside its own transaction. It becomes "sent", or stays "queued" for another try after 1, 5, 30 and then 120 minutes, or becomes "failed"
   once it has used `EMAIL_MAX_ATTEMPTS` tries. A message to an anonymised address is "skipped": nobody can receive it.
3. Nothing is ever deleted. A sent row is the record that the email went out; a failed row keeps its reason. What the message says is personal
   data, so a later retention rule can anonymise the old rows (core/personal_declarations.py, retention "notifications").
4. An email that carries a one-time link (the welcome link, a password reset, the confirmation of a new sign-in email) is queued with
   `sensitive=True`. The moment it is sent, its body and html are replaced by `SCRUBBED_BODY`, so the database and every backup never hold a
   link that still opens an account. A message that is waiting or failed keeps its body (it still has to be sent, or the office has to see what failed).

Without a worker (`FCB_ASYNC_TASKS` off: a laptop, the tests, the Windows app) `queue_email` sends the message at once after writing the row,
exactly as the old direct call did, so the demo and the tests behave as before and the table still records every email.

A message can in rare cases be sent twice: the mail server accepts it, and the worker is stopped before it saves "sent". The next try
then sends it again. That is the price of never losing one.
"""
import datetime
import logging
from collections import Counter, namedtuple

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import transaction
from django.utils import timezone

from . import brand
from .models import OutgoingEmail, User

logger = logging.getLogger("fcb.outbox")

BACKOFF_MINUTES = (1, 5, 30, 120)  # the wait after the first, second, third and every later failed try
STOP_AFTER_FAILURES = 3  # a batch stops after this many failures in a row: the mail server is down, so the rest waits for the next pass

SCRUBBED_BODY = "Body removed after sending (it held a one-time link)."  # what a sent sensitive email keeps instead of its words

Mail = namedtuple("Mail", "to subject body html user sensitive", defaults=("", None, False))  # the address, the words, optional HTML, the account, one-time link


def async_enabled():
    """True when a worker sends the mail (`FCB_ASYNC_TASKS`); False when it is sent at once, inside the call."""
    return bool(getattr(settings, "FCB_ASYNC_TASKS", False))


def batch_size():
    """How many emails one pass of the worker sends (`EMAIL_BATCH`, 50 unless changed)."""
    return max(1, int(settings.FCB.get("EMAIL_BATCH", 50)))


def max_attempts():
    """How many tries an email gets before it is marked failed (`EMAIL_MAX_ATTEMPTS`, 5 unless changed)."""
    return max(1, int(settings.FCB.get("EMAIL_MAX_ATTEMPTS", 5)))


def waiting():
    """How many emails are waiting to be sent (including those waiting for their next try)."""
    return OutgoingEmail.objects.filter(status="queued").count()


# --- writing to the queue ------------------------------------------------------------------------------------------

def queue_emails(mails, fail_silently=True, match_user=True):
    """Queue several emails in one write. `mails` are `Mail(to, subject, body, html, user)`. Returns the rows (an empty list when nothing was queued).

    `to` is one address. `user` is the account the email is about; when it is None and `match_user` is on, the account with that address is
    used, so anonymising the person later also scrubs the email. `sensitive` marks a body that holds a one-time link: it is replaced as soon
    as the email is sent (see the top of this file). A subject is cut to 300 characters. With the worker off (see the top of
    this file) each message is also sent at once. A failure to queue raises only when `fail_silently` is False; otherwise it is logged."""
    mails = list(mails)
    if not mails:
        return []
    try:
        found = {}
        if match_user:
            wanted = {mail.to.strip().lower() for mail in mails if mail.user is None}
            found = {email: pk for email, pk in User.objects.filter(email__in=wanted).values_list("email", "pk")} if wanted else {}
        rows = [OutgoingEmail(user_id=mail.user.pk if mail.user is not None else found.get(mail.to.strip().lower()), to_address=mail.to.strip(),
                              subject=" ".join(str(mail.subject).split())[:300], body=mail.body, html=mail.html or "",
                              sensitive=bool(mail.sensitive)) for mail in mails]
        with transaction.atomic():  # a savepoint: a failed insert must not poison the caller's transaction
            OutgoingEmail.objects.bulk_create(rows)
    except Exception:  # noqa: BLE001 - queueing must not fail a request that only wanted to send a message
        if not fail_silently:
            raise
        logger.exception("%s email(s) could not be queued", len(mails))
        return []
    if not async_enabled():
        for row in rows:
            process(row.pk)
    return rows


def queue_email(to, subject, body, html="", user=None, fail_silently=True, match_user=True, sensitive=False):
    """Queue one email (see `queue_emails`). Returns the row, or None when it could not be queued and `fail_silently` is on.
    Pass `sensitive=True` when the body holds a one-time link.

    This is the replacement for `django.core.mail.send_mail` everywhere in the project. `to` may also be a list of addresses: each gets its own
    row and its own message, so nobody sees who else was written to. Then the first row is returned."""
    addresses = [to] if isinstance(to, str) else list(to)
    rows = queue_emails([Mail(address, subject, body, html, user, sensitive) for address in addresses], fail_silently=fail_silently, match_user=match_user)
    return rows[0] if rows else None


# --- sending ------------------------------------------------------------------------------------------------------

def _not_sendable(row):
    """The plain reason a queued email must not be sent, or "" when it may be."""
    from .personal_data import STAND_IN_DOMAIN

    address = row.to_address.strip().lower()
    if not address or "@" not in address:
        return "There is no address to send to."
    if address.endswith("@" + STAND_IN_DOMAIN):
        return "The address was anonymised, so nobody can receive this."
    return ""


def _deliver(row, connection=None):
    """Hand one row to the mail server. Raises whatever the server or the connection raises."""
    message = EmailMultiAlternatives(subject=row.subject, body=row.body, to=[row.to_address], connection=connection)
    if row.html:
        message.attach_alternative(brand.email_html(row.html), "text/html")  # the logo header goes in front of HTML emails only
    message.send(fail_silently=False)


def _scrub_if_erased(row):
    """An email to a person who has been anonymised must not keep their address or the words once it is finished with (sent, or out of tries).

    The erasure approval writes a last email to the address the person had (the account's own address is already replaced by then), so the
    row is made after the scrub that cleared the person's other rows. Here the same rules are applied to it: the address becomes the stand-in,
    the subject and the words become the sentence "Text removed ...". The row stays as the record that the email went out. Returns True when the row changed."""
    from . import personal_data, personal_engine

    if row.user_id is None or not personal_data.is_anonymised(row.user):
        return False
    row.to_address = personal_engine.pseudonym(row, OutgoingEmail._meta.get_field("to_address"))
    sentence = personal_engine.scrub_text()
    row.subject, row.body, row.html, row.last_error = sentence, sentence, "", ""  # a mail server's error text can repeat the address
    return True


def process(pk, connection=None, now=None):
    """Try to send one queued email, in its own transaction. Returns "sent", "failed" (it will be tried again), "gave_up" (it used every try),
    "skipped" (it cannot be sent), or None (it is not queued, is not due yet, or another worker holds it).

    The row is locked while it is sent, so two workers never send the same message. A failure never raises: it is written to `last_error`."""
    now = now or timezone.now()
    with transaction.atomic():
        row = (OutgoingEmail.objects.select_for_update(skip_locked=True, of=("self",)).select_related("user")
               .filter(pk=pk, status="queued", next_attempt_at__lte=now).first())
        if row is None:
            return None
        reason = _not_sendable(row)
        if reason:
            row.status, row.last_error = "skipped", reason
            row.save(update_fields=["status", "last_error", "updated_at"])
            return "skipped"
        row.attempts += 1
        try:
            _deliver(row, connection)
        except Exception as error:  # noqa: BLE001 - any failure of one message must not stop the rest
            logger.warning("Email %s could not be sent (try %s of %s): %s", row.pk, row.attempts, max_attempts(), type(error).__name__)
            row.last_error = f"{type(error).__name__}: {error}"[:255]
            gave_up = row.attempts >= max_attempts()
            if gave_up:
                row.status = "failed"
                _scrub_if_erased(row)
            else:
                row.next_attempt_at = now + datetime.timedelta(minutes=BACKOFF_MINUTES[min(row.attempts, len(BACKOFF_MINUTES)) - 1])
            result = "gave_up" if gave_up else "failed"
        else:
            row.status, row.sent_at, row.last_error = "sent", timezone.now(), ""
            if row.sensitive:  # a one-time link must not stay in the database (or a backup) once it has been delivered
                row.body, row.html = SCRUBBED_BODY, ""
            _scrub_if_erased(row)
            result = "sent"
        row.save(update_fields=["status", "attempts", "next_attempt_at", "sent_at", "last_error", "to_address", "subject", "body", "html", "updated_at"])
        return result


def send_batch(limit=None):
    """Send up to `limit` due emails (`EMAIL_BATCH` when not given), oldest first, over one mail connection. Returns a dict of counts:
    `sent`, `failed`, `gave_up`, `skipped`. Safe to run in several workers at once. Stops early after three failures in a row.

    This is what the worker calls on every pass. It needs no request."""
    limit = batch_size() if limit is None else max(0, int(limit))
    now = timezone.now()
    ids = list(OutgoingEmail.objects.filter(status="queued", next_attempt_at__lte=now).order_by("next_attempt_at", "created_at")
               .values_list("pk", flat=True)[:limit])
    counts, in_a_row = Counter(), 0
    if not ids:
        return dict(counts)
    connection = get_connection()
    try:
        for pk in ids:
            result = process(pk, connection)
            if result is None:
                continue
            counts[result] += 1
            in_a_row = in_a_row + 1 if result in ("failed", "gave_up") else 0
            if result in ("failed", "gave_up"):
                connection.close()  # a connection that just failed is not trusted: the next message opens a new one
            if in_a_row >= STOP_AFTER_FAILURES:
                logger.warning("Email sending stopped after %s failures in a row; %s still waiting", in_a_row, waiting())
                break
    finally:
        connection.close()
    return dict(counts)
