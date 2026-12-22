"""One pass of the background worker, and the file that shows it is alive.

`manage.py run_worker` calls `run_cycle` over and over. A pass does, in this order:
1. sends the emails that are due (`core/outbox.py`);
2. asks every switched-on module for its background tasks (`FCBModule.background_tasks()`): each is a function that does a little waiting work
   (the Service Desk renders letter and card PDFs) and returns how many items it handled.
A task that raises is logged and the others still run. The pass returns the total handled: the loop sleeps only when that is zero, so a long
queue is worked through without waiting between passes.
"""
import logging
import os
import tempfile
from pathlib import Path

from . import outbox
from .modules import registry

logger = logging.getLogger("fcb.worker")


def run_cycle():
    """Do one pass over the waiting work. Returns how many items were handled (emails and module tasks together)."""
    handled = sum(outbox.send_batch().values())
    for module in registry.enabled():
        for task in module.background_tasks():
            try:
                handled += int(task() or 0)
            except Exception:  # noqa: BLE001 - one failing task must not stop the others or the worker
                logger.exception("Background task %s.%s failed", module.key, getattr(task, "__name__", "task"))
    return handled


def heartbeat_path():
    """The file the worker touches on every pass (`FCB_WORKER_HEARTBEAT`, or a file in the system's temporary folder)."""
    return Path(os.environ.get("FCB_WORKER_HEARTBEAT") or Path(tempfile.gettempdir()) / "fcb-worker-heartbeat")


def beat():
    """Touch the heartbeat file. Docker's health check for the worker reads its age: a worker that stopped looping has an old file."""
    try:
        path = heartbeat_path()
        path.touch()
        os.utime(path, None)
    except OSError:
        logger.warning("The worker's heartbeat file could not be written")
