"""How modules talk without importing each other.

A module announces what happened; any module can react. Handlers run after the
database transaction commits, and a failing handler is logged but never breaks
the action that triggered it.

    # modules/bookings/services.py
    events.publish("booking.approved", booking_id=str(booking.id))

    # modules/notices/handlers.py
    @events.subscribe("booking.approved")
    def tell_organisers(booking_id): ...

Every event a module publishes is listed in its README.
"""
import logging
from collections import defaultdict

from django.db import transaction

logger = logging.getLogger("fcb.events")
_handlers = defaultdict(list)


def subscribe(event_name):
    def decorator(fn):
        if fn not in _handlers[event_name]:
            _handlers[event_name].append(fn)
        return fn

    return decorator


def publish(event_name, **payload):
    def run():
        for handler in list(_handlers.get(event_name, [])):
            try:
                handler(**payload)
            except Exception:  # noqa: BLE001 - one bad handler must not break the others
                logger.exception("Handler %s failed for %s", handler.__qualname__, event_name)

    transaction.on_commit(run)


def handlers_for(event_name):
    return list(_handlers.get(event_name, []))
