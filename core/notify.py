"""Send in-portal notifications (and optional email copies)."""
from django.conf import settings

from .models import Notification
from .outbox import Mail, queue_emails


def notify(users, title, body="", link="", kind="general", email=False):
    """Put a notification in each person's inbox. Returns the number sent.

    With `email` on, each person also gets the same words by email. The emails are written to the outbox in one go (core/outbox.py) and sent by
    the worker, so telling a whole batch never makes the request wait for the mail server; without a worker they are sent at once."""
    recipients = [u for u in users if u is not None and u.is_active]
    Notification.objects.bulk_create(
        [Notification(user=u, title=title[:200], body=body, link=link, kind=kind) for u in recipients]
    )
    if email and recipients:
        full_link = f"{settings.SITE_URL}{link}" if link.startswith("/") else link
        text = f"{body}\n\n{full_link}".strip()
        queue_emails([Mail(user.email, title, text, "", user) for user in recipients])
    return len(recipients)
