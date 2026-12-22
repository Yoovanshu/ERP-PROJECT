"""The background worker: sends the waiting emails and does the waiting module tasks (letter and card PDFs), every few seconds.

    python manage.py run_worker                 loop until stopped (SIGTERM or Ctrl+C), the way the `worker` container runs it
    python manage.py run_worker --once          one pass, then exit (a cron job or a test)
    python manage.py run_worker --interval 2    seconds to wait when there was nothing to do (default WORKER_INTERVAL_SECONDS, 5)

Several workers may run at once: each item is locked while it is handled, so none is done twice. When stopped the worker finishes the item it is
on and leaves. See core/worker.py for what a pass does and core/outbox.py for the email queue.
"""
import logging

from django.conf import settings
from django.core.management.base import BaseCommand

from core import worker
from core.loop import refresh_connections, stop_on_signals

logger = logging.getLogger("fcb.worker")


class Command(BaseCommand):
    help = "Send waiting emails and do waiting background tasks (letter and card PDFs) in a loop."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Do one pass and exit.")
        parser.add_argument("--interval", type=float, default=None, help="Seconds to wait when there was nothing to do.")

    def handle(self, *args, **options):
        interval = options["interval"] if options["interval"] is not None else float(settings.FCB.get("WORKER_INTERVAL_SECONDS", 5))
        if not getattr(settings, "FCB_ASYNC_TASKS", False):
            self.stderr.write("Note: FCB_ASYNC_TASKS is off, so the site does its own sending and nothing waits for this worker. Waiting items are still handled.")
        logger.info("Worker started (a pass every %s seconds when idle)", interval)
        with stop_on_signals() as stopper:
            while True:
                refresh_connections()  # a database connection that went away while idle is replaced, not reused
                try:
                    handled = worker.run_cycle()
                except Exception:  # noqa: BLE001 - the loop must survive a bad pass (a database blip) and try again
                    logger.exception("Worker pass failed")
                    handled = 0
                worker.beat()
                if options["once"] or stopper.stopped:
                    break
                if not handled:
                    stopper.wait(interval)
        logger.info("Worker stopped")
