"""Run every module's scheduled jobs (expire hall holds, send reminders, switch off leavers...).

    python manage.py run_jobs                     run them once, now
    python manage.py run_jobs --lease             once, but only if no other jobs loop holds the lease (see below)
    python manage.py run_jobs --every 300         the loop the `jobs` container runs: a round every 300 seconds until stopped (SIGTERM)

The jobs must not run twice at once. However many `jobs` containers are started, only one round runs per interval: before a round the loop takes
the lease `scheduled-jobs` (core/leases.py, a row in the database: a PostgreSQL session lock would not survive PgBouncer's transaction pooling),
and keeps it until the next round is due, so a second loop that wakes a moment later finds it held and skips that round. A loop that dies leaves
a lease that runs out by itself (`JOBS_LEASE_SECONDS`, 15 minutes), after which another loop takes over. `--every` always uses the lease;
a plain `run_jobs` does not, so a person can run the jobs by hand any time.
"""
import datetime
import logging

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from core import leases
from core.loop import refresh_connections, stop_on_signals
from core.modules import registry

logger = logging.getLogger("fcb.jobs")


class Command(BaseCommand):
    help = "Run scheduled jobs from all enabled modules."

    def add_arguments(self, parser):
        parser.add_argument("--lease", action="store_true", help="Run only if no other jobs loop holds the lease.")
        parser.add_argument("--every", type=int, default=0, metavar="SECONDS", help="Keep running a round every SECONDS until stopped. Implies --lease.")

    def handle(self, *args, **options):
        every = options["every"]
        interval = every or int(settings.FCB.get("JOBS_INTERVAL_SECONDS", 300))
        if not every:
            self.run_round(options["lease"], interval)
            return
        with stop_on_signals() as stopper:
            while not stopper.stopped:
                refresh_connections()  # a connection that went away while the loop slept is replaced, not reused
                try:
                    self.run_round(True, interval)
                except Exception:  # noqa: BLE001 - the loop must survive a database blip and try again next round
                    logger.exception("A round of scheduled jobs failed")
                stopper.wait(every)

    def run_round(self, lease, interval):
        """One round of every module's jobs. With `lease`, skipped (and said so) when another loop holds the lease; otherwise the lease is kept until
        the next round is due. Returns True when the jobs ran."""
        holder = leases.holder_id()
        started = timezone.now()
        if lease and not leases.acquire(leases.JOBS, holder, int(settings.FCB.get("JOBS_LEASE_SECONDS", 900)), now=started):
            self.stdout.write("  Another jobs loop holds the lease: this round is skipped.")
            return False
        try:
            for module in registry.enabled():
                for job in module.scheduled_jobs():
                    try:
                        result = job()
                        self.stdout.write(f"  {module.key}.{job.__name__}: {result if result is not None else 'ok'}")
                    except Exception:  # noqa: BLE001 - one failing job must not stop the rest
                        logger.exception("Job %s.%s failed", module.key, job.__name__)
                        self.stderr.write(f"  {module.key}.{job.__name__}: failed (see log)")
        finally:
            if lease:  # keep other loops away until this round's successor is due (a few seconds early, so a loop on the same beat is not locked out)
                leases.hold_until(leases.JOBS, holder, started + datetime.timedelta(seconds=max(0, interval - 5)))
        return True
