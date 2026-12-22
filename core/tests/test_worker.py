"""One pass of the worker: emails first, then every module's background tasks, and one failing task never stops the others."""
import io
import time

import pytest
from django.core import mail
from django.core.management import call_command

from core import outbox, worker


class Task:
    key = "tasks"

    def __init__(self, *tasks):
        self.tasks = tasks

    def background_tasks(self):
        return list(self.tasks)


@pytest.fixture
def worker_mode(settings):
    settings.FCB_ASYNC_TASKS = True


def test_a_pass_sends_the_due_emails_and_runs_the_module_tasks_and_adds_up_what_was_handled(worker_mode, db, monkeypatch):
    outbox.queue_email("a@test.example", "S", "B")
    outbox.queue_email("b@test.example", "S", "B")
    ran = []
    monkeypatch.setattr(worker.registry, "enabled", lambda: [Task(lambda: ran.append("one") or 3, lambda: ran.append("two") or 0)])
    assert worker.run_cycle() == 5  # two emails and three items from the first task
    assert ran == ["one", "two"] and len(mail.outbox) == 2


def test_a_task_that_raises_is_logged_and_the_others_still_run(worker_mode, db, monkeypatch, caplog):
    def broken():
        raise RuntimeError("the PDF engine crashed")

    monkeypatch.setattr(worker.registry, "enabled", lambda: [Task(broken, lambda: 2)])
    assert worker.run_cycle() == 2
    assert "Background task tasks.broken failed" in caplog.text


def test_run_worker_once_does_one_pass_and_touches_the_heartbeat_file(worker_mode, db, monkeypatch, tmp_path):
    beat = tmp_path / "alive"
    monkeypatch.setenv("FCB_WORKER_HEARTBEAT", str(beat))
    outbox.queue_email("a@test.example", "S", "B")
    call_command("run_worker", "--once", stdout=io.StringIO(), stderr=io.StringIO())
    assert len(mail.outbox) == 1 and beat.exists() and time.time() - beat.stat().st_mtime < 30


def test_run_worker_survives_a_pass_that_fails(worker_mode, db, monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("FCB_WORKER_HEARTBEAT", str(tmp_path / "alive"))

    def explode():
        raise RuntimeError("the database blipped")

    monkeypatch.setattr(worker, "run_cycle", explode)
    call_command("run_worker", "--once", stdout=io.StringIO(), stderr=io.StringIO())
    assert "Worker pass failed" in caplog.text


def test_the_worker_says_so_when_the_site_is_not_set_up_to_wait_for_it(db, settings):
    settings.FCB_ASYNC_TASKS = False
    err = io.StringIO()
    call_command("run_worker", "--once", stdout=io.StringIO(), stderr=err)
    assert "FCB_ASYNC_TASKS is off" in err.getvalue()


def test_a_module_that_adds_no_tasks_is_fine(db):
    from core.modules import FCBModule

    assert FCBModule().background_tasks() == []
