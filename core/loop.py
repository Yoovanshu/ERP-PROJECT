"""A loop that stops cleanly when the server asks it to.

`docker compose stop` (and a restart, and an update) sends SIGTERM. A worker that is in the middle of an email or a PDF should finish that one and
then leave, not be cut off halfway and sent again by the next worker. So a long-running command wraps its loop like this:

    with stop_on_signals() as stopper:
        while not stopper.stopped:
            do_one_round()
            stopper.wait(5)          # sleeps, but wakes at once when told to stop

The handlers are put back when the block ends. Where signals cannot be caught (a thread other than the main one), the loop simply runs until the
process is stopped.
"""
import contextlib
import signal
import threading

from django.db import connections


class Stopper:
    """Remembers that a stop was asked for, and lets a sleeping loop wake up at once."""

    def __init__(self):
        self._event = threading.Event()

    @property
    def stopped(self):
        return self._event.is_set()

    def stop(self, *args):
        """Ask the loop to stop. Also usable as a signal handler."""
        self._event.set()

    def wait(self, seconds):
        """Sleep up to `seconds`; returns True when a stop was asked for in the meantime."""
        return self._event.wait(seconds)


def refresh_connections():
    """Replace a database connection that has gone stale while a loop slept (PgBouncer restarted, an idle timeout) before the next round uses it.

    This is Django's `close_old_connections`, except that a connection inside an open transaction (a test) is left alone."""
    for connection in connections.all():
        if not connection.in_atomic_block:
            connection.close_if_unusable_or_obsolete()


@contextlib.contextmanager
def stop_on_signals():
    """Yield a `Stopper` that SIGTERM and SIGINT (Ctrl+C) set. The earlier signal handlers come back when the block ends."""
    stopper = Stopper()
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for name in ("SIGTERM", "SIGINT"):
            if hasattr(signal, name):
                previous[getattr(signal, name)] = signal.signal(getattr(signal, name), stopper.stop)
    try:
        yield stopper
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
