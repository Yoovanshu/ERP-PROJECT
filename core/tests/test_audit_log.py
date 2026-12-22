"""The audit log nobody can change: append only, hash chained, checked daily and against anchors saved outside the database.

PostgreSQL tests (the trigger, concurrent writers) are skipped on SQLite. Run them against a throwaway server:

    DATABASE_URL=postgres://postgres:test@localhost:55432/fcb pytest core/tests/test_audit_log.py
"""
import datetime
import io
import logging
import re
import threading
from importlib import import_module

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, transaction
from django.db.models import ProtectedError
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from core import audit, audit_verify
from core.audit_hash import event_hash, fields_of
from core.models import AuditEvent, AuditLogError

postgres_only = pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL")
ANCHOR = re.compile(r"^FCB-AUDIT-ANCHOR id=\d+ hash=[0-9a-f]{64} at=\S+$")


def write(count, **fields):
    return [audit.log("create", summary=f"Event {n}", changes={"n": n}, **fields) for n in range(count)]


def raw(sql, *params):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


# --- the chain ---------------------------------------------------------------------------------------------------------------

def test_every_event_is_chained_to_the_one_before_it(db):
    first, second, third = write(3)
    assert first.prev_hash == "" and len(first.hash) == 64
    assert second.prev_hash == first.hash and third.prev_hash == second.hash
    assert all(e.hash == event_hash(fields_of(e), e.prev_hash) for e in AuditEvent.objects.all())


def test_the_hash_does_not_depend_on_the_order_of_keys_or_on_the_database_id(db):
    event = audit.log("update", summary="x", changes={"b": 1, "a": {"d": 2, "c": 3}})
    reordered = dict(fields_of(event), changes={"a": {"c": 3, "d": 2}, "b": 1})
    assert event_hash(reordered, event.prev_hash) == event.hash
    assert "id" not in fields_of(event)


def test_a_clean_log_verifies_and_the_command_says_so(db, capsys):
    write(5)
    result = audit_verify.verify_chain()
    assert result.ok and result.count == 5 and result.last_hash == AuditEvent.objects.order_by("-id").first().hash
    call_command("verify_audit_log")
    assert f"Audit log intact: 5 events, last hash {result.last_hash}" in capsys.readouterr().out


def test_an_empty_log_is_intact(db):
    assert audit_verify.verify_chain().ok
    call_command("verify_audit_log")


def test_verifying_from_an_event_onwards_trusts_the_one_before(db):
    events = write(6)
    result = audit_verify.verify_chain(since_id=events[3].id)
    assert result.ok and result.count == 3


# --- nothing can change a row at application level ---------------------------------------------------------------------------

def test_a_saved_event_cannot_be_saved_again(db):
    event = write(1)[0]
    event.summary = "rewritten"
    with pytest.raises(AuditLogError):
        event.save()
    with pytest.raises(AuditLogError):
        event.save(update_fields=["summary"])
    assert AuditEvent.objects.get(pk=event.pk).summary == "Event 0"


def test_an_event_cannot_be_deleted_or_updated_in_bulk(db):
    event = write(2)[0]
    with pytest.raises(AuditLogError):
        event.delete()
    with pytest.raises(AuditLogError):
        AuditEvent.objects.all().delete()
    with pytest.raises(AuditLogError):
        AuditEvent.objects.filter(pk=event.pk).update(summary="x")
    with pytest.raises(AuditLogError):
        AuditEvent.objects.bulk_update([event], ["summary"])
    with pytest.raises(AuditLogError):
        AuditEvent.objects.bulk_create([AuditEvent(action="create", summary="sneaked in")])
    assert AuditEvent.objects.count() == 2 and audit_verify.verify_chain().ok


def test_a_person_with_audit_events_cannot_be_deleted(db, make_user):
    person = make_user("gone@test.example")
    audit.log("update", summary="did something", actor=person)
    with pytest.raises(ProtectedError):
        person.delete()


# --- tampering shows ---------------------------------------------------------------------------------------------------------

def test_a_row_changed_behind_the_applications_back_is_found(db):
    events = write(5)
    raw("UPDATE core_auditevent SET summary = %s WHERE id = %s", "quietly rewritten", events[2].id)
    result = audit_verify.verify_chain()
    assert not result.ok and result.problem.id == events[2].id and result.problem.kind == "hash"
    assert result.count == 2 and result.problem.found != result.problem.expected
    with pytest.raises(CommandError, match=f"Event {events[2].id} does not match its own hash"):
        call_command("verify_audit_log")


def test_a_row_removed_from_the_middle_is_found_at_the_row_after_it(db):
    events = write(5)
    raw("DELETE FROM core_auditevent WHERE id = %s", events[2].id)
    result = audit_verify.verify_chain()
    assert not result.ok and result.problem.id == events[3].id and result.problem.kind == "link"
    assert result.problem.expected == events[1].hash and result.problem.found == events[2].hash
    with pytest.raises(CommandError, match="Broken link"):
        call_command("verify_audit_log")


def test_rows_removed_from_the_start_are_found(db):
    events = write(4)
    raw("DELETE FROM core_auditevent WHERE id = %s", events[0].id)
    result = audit_verify.verify_chain()
    assert not result.ok and result.problem.id == events[1].id and result.problem.expected == ""
    assert "first row in the log" in audit_verify.describe(result.problem)


def test_a_row_changed_in_the_changes_column_is_found(db):
    events = write(3)
    raw("UPDATE core_auditevent SET changes = %s WHERE id = %s", '{"n": 99}', events[1].id)
    assert audit_verify.verify_chain().problem.id == events[1].id


# --- anchors ---------------------------------------------------------------------------------------------------------------

def test_the_daily_job_writes_one_anchor_line_and_only_once_a_day(db, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    write(3)
    last = AuditEvent.objects.order_by("-id").first()
    assert audit.anchor_job().startswith("Audit log checked: chain intact, 3 events")
    lines = [r.getMessage() for r in caplog.records if r.name == "fcb.security" and "ANCHOR" in r.getMessage()]
    assert len(lines) == 1 and ANCHOR.match(lines[0]) and f"id={last.id} hash={last.hash}" in lines[0]
    assert audit.anchor_job() == "already checked today"
    assert len([r for r in caplog.records if "ANCHOR" in r.getMessage()]) == 1
    tomorrow = timezone.now() + datetime.timedelta(days=1)
    assert audit_verify.run_daily_check(now=tomorrow).startswith("Audit log checked")
    assert len([r for r in caplog.records if "ANCHOR" in r.getMessage()]) == 2


def _next_day_check(offset=1):
    return audit_verify.run_daily_check(now=timezone.now() + datetime.timedelta(days=offset))


def test_the_daily_check_notices_rows_cut_from_the_end_of_the_log(db, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    write(4)
    assert audit.anchor_job().startswith("Audit log checked: chain intact")
    keep = list(AuditEvent.objects.order_by("id").values_list("id", flat=True)[:2])
    raw("DELETE FROM core_auditevent WHERE id > %s", keep[1])  # the tail goes, the check's own event with it: the chain alone still looks fine
    summary = _next_day_check()
    assert "removed or rebuilt" in summary
    assert any("FCB-AUDIT-ALERT" in r.getMessage() for r in caplog.records)
    assert audit_verify.last_status()["ok"] is False


def test_the_daily_check_notices_an_emptied_log_after_an_earlier_check(db, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    write(2)
    audit.anchor_job()
    raw("DELETE FROM core_auditevent")
    assert audit_verify.run_daily_check(now=timezone.now() + datetime.timedelta(days=1)) == "AUDIT LOG EMPTIED"
    assert any("FCB-AUDIT-ALERT the audit log is empty" in r.getMessage() for r in caplog.records)


def test_the_daily_check_stays_quiet_when_the_log_only_grew(db, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    write(3)
    audit.anchor_job()
    write(2)
    assert "intact" in _next_day_check() and "removed" not in _next_day_check(2)
    assert not any("FCB-AUDIT-ALERT" in r.getMessage() for r in caplog.records)


def test_the_scheduler_runs_the_daily_anchor_job(db):
    from core.modules import registry

    assert audit.anchor_job in registry.get("core").scheduled_jobs()


def test_the_daily_job_records_its_result_in_the_log_and_for_the_audit_page(db):
    write(2)
    audit.anchor_job()
    check = AuditEvent.objects.get(action="audit_check")
    assert check.changes["ok"] is True and check.changes["events"] == 2
    assert audit_verify.last_status()["ok"] is True
    audit_verify.cache.clear()
    assert audit_verify.last_status()["events"] == 2  # still known after the cache is emptied: it is read back from the log
    assert audit_verify.verify_chain().ok  # the check event is itself part of the chain


def test_a_broken_chain_is_reported_loudly_by_the_daily_job(db, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    events = write(4)
    raw("UPDATE core_auditevent SET summary = %s WHERE id = %s", "tampered", events[1].id)
    assert "CHAIN BROKEN" in audit.anchor_job()
    assert any("FCB-AUDIT-ALERT" in r.getMessage() and r.levelno == logging.ERROR for r in caplog.records)
    assert audit_verify.last_status()["ok"] is False


def anchors_file(tmp_path, *events, extra=""):
    lines = [f"Oct 18 03:00:01 server fcb-jobs[1]: {audit_verify.anchor_line(e)}" for e in events]
    path = tmp_path / "anchors.txt"
    path.write_text("\n".join(["unrelated journal line", *lines, extra]), encoding="utf-8")
    return path


def test_saved_anchors_that_still_match_pass(db, tmp_path, capsys):
    events = write(4)
    path = anchors_file(tmp_path, events[1], events[3])
    call_command("verify_audit_log", anchors=str(path))
    out = capsys.readouterr().out
    assert "Audit log intact: 4 events" in out and "All 2 saved anchors match the log." in out


def test_anchors_can_be_piped_in_from_the_journal(db, monkeypatch, capsys):
    events = write(3)
    monkeypatch.setattr("sys.stdin", io.StringIO(f"Oct 18 03:00 jobs: {audit_verify.anchor_line(events[2])}\n"))
    call_command("verify_audit_log", anchors="-")
    assert "All 1 saved anchors match the log." in capsys.readouterr().out


def test_a_chain_rewritten_after_an_anchor_was_saved_is_caught_by_the_anchor(db, tmp_path):
    events = write(4)
    path = anchors_file(tmp_path, events[3])
    # Someone rewrites the last event AND recomputes its hash, so the chain itself still verifies...
    forged = dict(fields_of(events[3]), summary="rewritten")
    raw("UPDATE core_auditevent SET summary = %s, hash = %s WHERE id = %s", "rewritten", event_hash(forged, events[3].prev_hash), events[3].id)
    assert audit_verify.verify_chain().ok
    # ...but the anchor, saved outside the database, no longer matches.
    with pytest.raises(CommandError, match="chain was rewritten"):
        call_command("verify_audit_log", anchors=str(path))


def test_removing_the_last_events_is_caught_by_the_anchor(db, tmp_path):
    events = write(4)
    path = anchors_file(tmp_path, events[3])
    raw("DELETE FROM core_auditevent WHERE id = %s", events[3].id)
    assert audit_verify.verify_chain().ok  # a shorter chain is still a chain
    with pytest.raises(CommandError, match="is missing from the log"):
        call_command("verify_audit_log", anchors=str(path))


def test_an_anchors_file_with_no_anchors_or_that_is_missing_is_an_error(db, tmp_path):
    write(1)
    empty = tmp_path / "empty.txt"
    empty.write_text("nothing here\n", encoding="utf-8")
    with pytest.raises(CommandError, match="No FCB-AUDIT-ANCHOR lines"):
        call_command("verify_audit_log", anchors=str(empty))
    with pytest.raises(CommandError, match="was not found"):
        call_command("verify_audit_log", anchors=str(tmp_path / "missing.txt"))


# --- the migration ------------------------------------------------------------------------------------------------------------

def test_the_migration_gives_old_events_a_chain_that_verifies(db, settings):
    settings.MIGRATION_MODULES = {}  # the suite runs with migrations switched off; read them for this one test
    state = MigrationExecutor(connection).loader.project_state(("core", "0004_audit_log_chain"))
    Old = state.apps.get_model("core", "AuditEvent")  # the table as migration 0004 sees it, with none of today's guards
    for n in range(5):
        Old.objects.create(action="create", summary=f"Old {n}", changes={"n": n}, ip="2001:db8::1" if n % 2 else "203.0.113.9")
    assert not audit_verify.verify_chain().ok  # no hashes yet
    import_module("core.migrations.0004_audit_log_chain").fill_hashes(state.apps, None)
    result = audit_verify.verify_chain()
    assert result.ok and result.count == 5
    audit.log("update", summary="after the migration")  # new events continue the chain
    assert audit_verify.verify_chain().count == 6


# --- PostgreSQL: the database itself refuses --------------------------------------------------------------------------------

@postgres_only
def test_postgres_refuses_to_update_delete_or_truncate_the_audit_log(db):
    migration = import_module("core.migrations.0004_audit_log_chain")
    raw(migration.CREATE_TRIGGERS)  # tests run without migrations, so add the trigger here (rolled back with the test)
    event = write(2)[0]
    raw("SET CONSTRAINTS ALL IMMEDIATE")  # the test's own inserts left deferred foreign key checks pending, which would stop a TRUNCATE first
    for sql in ("UPDATE core_auditevent SET summary = 'x'", "DELETE FROM core_auditevent", "TRUNCATE core_auditevent"):
        with pytest.raises(DatabaseError, match="The audit log cannot be changed or deleted"), transaction.atomic():
            raw(sql)
    assert AuditEvent.objects.count() == 2 and audit_verify.verify_chain().ok
    write(1)  # adding is still fine
    assert AuditEvent.objects.filter(pk=event.pk).exists()


@postgres_only
def test_postgres_trigger_can_be_dropped_again_by_the_reverse_migration(db):
    migration = import_module("core.migrations.0004_audit_log_chain")
    raw(migration.CREATE_TRIGGERS)
    raw(migration.DROP_TRIGGERS)
    event = write(1)[0]
    raw("UPDATE core_auditevent SET summary = %s WHERE id = %s", "now allowed", event.id)


@postgres_only
@pytest.mark.django_db(transaction=True)
def test_postgres_concurrent_writers_keep_one_unbroken_chain():
    barrier, errors = threading.Barrier(4), []

    def writer(name):
        try:
            barrier.wait()
            for n in range(15):
                audit.log("create", summary=f"{name} {n}")
        except Exception as error:  # noqa: BLE001 - reported below
            errors.append(error)
        finally:
            connection.close()

    threads = [threading.Thread(target=writer, args=(f"t{i}",)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert AuditEvent.objects.count() == 60
    assert len({e.prev_hash for e in AuditEvent.objects.all()}) == 60  # nobody shares a predecessor: one chain, no forks
    assert audit_verify.verify_chain().ok
