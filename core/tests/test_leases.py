"""The jobs lease: only one scheduled-jobs loop runs a round at a time, and a dead loop's lease runs out."""
import datetime
import io
import os
import signal
import sys

import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from core import leases, loop, worker
from core.models import JobLease

PostgresOnly = pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL (run with DATABASE_URL set)")
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="sends SIGTERM to this process")
NAME = "scheduled-jobs"


def ago(seconds):
    return timezone.now() - datetime.timedelta(seconds=seconds)


# --- the lease ---------------------------------------------------------------------------------------------------

def test_the_first_to_ask_gets_the_lease_and_a_second_holder_is_refused(db):
    assert leases.acquire(NAME, "container-a", 600) is True
    assert leases.acquire(NAME, "container-b", 600) is False
    assert leases.holder_of(NAME) == "container-a"


def test_the_holder_may_renew_its_own_lease_at_any_time(db):
    assert leases.acquire(NAME, "container-a", 60)
    assert leases.acquire(NAME, "container-a", 900)
    assert JobLease.objects.get(pk=NAME).expires_at > timezone.now() + datetime.timedelta(seconds=600)


def test_a_lease_that_has_run_out_can_be_taken_by_anyone_so_a_dead_loop_is_replaced(db):
    assert leases.acquire(NAME, "container-a", 600, now=ago(1000))  # taken long ago, never renewed: container-a died
    assert leases.holder_of(NAME) is None
    assert leases.acquire(NAME, "container-b", 600) is True
    assert leases.holder_of(NAME) == "container-b" and JobLease.objects.count() == 1  # the row is rewritten, not added


def test_hold_until_moves_only_our_own_lease_and_release_frees_it(db):
    leases.acquire(NAME, "container-a", 60)
    assert leases.hold_until(NAME, "container-b", timezone.now() + datetime.timedelta(hours=1)) is False
    assert leases.hold_until(NAME, "container-a", timezone.now() + datetime.timedelta(hours=1)) is True
    assert leases.acquire(NAME, "container-b", 60) is False
    assert leases.release(NAME, "container-a") and leases.acquire(NAME, "container-b", 60)


@PostgresOnly
@pytest.mark.django_db(transaction=True)
def test_when_many_processes_ask_at_the_same_moment_exactly_one_wins():
    import threading

    from django.db import connections

    wins, errors = [], []
    barrier = threading.Barrier(8)

    def ask(n):
        try:
            barrier.wait()
            wins.append(leases.acquire(NAME, f"container-{n}", 600))
        except Exception as error:  # noqa: BLE001
            errors.append(repr(error))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=ask, args=(n,)) for n in range(8)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    assert not errors and wins.count(True) == 1 and wins.count(False) == 7


# --- run_jobs ------------------------------------------------------------------------------------------------------

class FakeModule:
    key = "fake"

    def __init__(self):
        self.runs = 0

    def scheduled_jobs(self):
        def count_the_run():
            self.runs += 1
            return "counted"

        return [count_the_run]


@pytest.fixture
def fake_jobs(monkeypatch):
    fake = FakeModule()
    from core.management.commands import run_jobs

    monkeypatch.setattr(run_jobs.registry, "enabled", lambda: [fake])
    return fake


def run_jobs(*args):
    out = io.StringIO()
    call_command("run_jobs", *args, stdout=out, stderr=io.StringIO())
    return out.getvalue()


def test_a_plain_run_does_not_use_the_lease_so_a_person_can_always_run_the_jobs(db, fake_jobs):
    leases.acquire(NAME, "another-container", 600)
    run_jobs()
    assert fake_jobs.runs == 1


def test_with_the_lease_a_round_is_skipped_while_another_loop_holds_it(db, fake_jobs):
    leases.acquire(NAME, "another-container", 600)
    assert "skipped" in run_jobs("--lease")
    assert fake_jobs.runs == 0


def test_with_the_lease_the_round_runs_and_keeps_others_away_until_the_next_one_is_due(db, fake_jobs, monkeypatch):
    monkeypatch.setattr(leases, "holder_id", lambda: "container-a")
    assert "counted" in run_jobs("--lease")
    assert fake_jobs.runs == 1
    monkeypatch.setattr(leases, "holder_id", lambda: "container-b")  # a second loop wakes a moment later
    assert "skipped" in run_jobs("--lease") and fake_jobs.runs == 1
    due = JobLease.objects.get(pk=NAME).expires_at
    assert datetime.timedelta(seconds=280) < due - timezone.now() <= datetime.timedelta(seconds=300)  # JOBS_INTERVAL_SECONDS (300), a few seconds early


def test_a_lease_left_by_a_dead_loop_does_not_stop_the_jobs_for_ever(db, fake_jobs):
    leases.acquire(NAME, "dead-container", 900, now=ago(2000))
    assert "counted" in run_jobs("--lease") and fake_jobs.runs == 1


def test_a_failing_job_does_not_stop_the_round_or_leave_the_lease_stuck(db, monkeypatch):
    from core.management.commands import run_jobs as command

    class Mixed:
        key = "mixed"

        def scheduled_jobs(self):
            def broken():
                raise RuntimeError("a job broke")

            def fine():
                return "fine"

            return [broken, fine]

    monkeypatch.setattr(command.registry, "enabled", lambda: [Mixed()])
    out = io.StringIO()
    call_command("run_jobs", "--lease", stdout=out, stderr=io.StringIO())
    assert "mixed.fine: fine" in out.getvalue()
    assert JobLease.objects.get(pk=NAME).expires_at < timezone.now() + datetime.timedelta(seconds=301)


def test_the_loop_runs_a_round_every_interval_until_it_is_told_to_stop(db, fake_jobs, monkeypatch):
    waits = []

    def wait(self, seconds):
        waits.append(seconds)
        if len(waits) == 3:
            self.stop()
        return self.stopped

    monkeypatch.setattr(loop.Stopper, "wait", wait)
    run_jobs("--every", "120")
    assert fake_jobs.runs == 3 and waits == [120, 120, 120]


# --- stopping cleanly ----------------------------------------------------------------------------------------------

def test_a_stopper_wakes_a_sleeping_loop_at_once():
    stopper = loop.Stopper()
    assert stopper.wait(0.01) is False and not stopper.stopped
    stopper.stop()
    assert stopper.wait(5) is True and stopper.stopped


@posix_only
def test_sigterm_ends_the_worker_after_the_pass_it_is_on_and_the_old_handler_comes_back(db, monkeypatch, tmp_path):
    monkeypatch.setenv("FCB_WORKER_HEARTBEAT", str(tmp_path / "alive"))
    passes = []

    def one_pass():
        passes.append(1)
        if len(passes) == 2:
            os.kill(os.getpid(), signal.SIGTERM)  # `docker compose stop`
        return 1

    monkeypatch.setattr(worker, "run_cycle", one_pass)
    before = signal.getsignal(signal.SIGTERM)
    call_command("run_worker", "--interval", "0.01", stdout=io.StringIO(), stderr=io.StringIO())
    assert len(passes) == 2  # the pass that was running finished, and no third began
    assert signal.getsignal(signal.SIGTERM) == before
    assert (tmp_path / "alive").exists()
