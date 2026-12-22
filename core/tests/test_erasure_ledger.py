"""The erasure ledger: one line per anonymised person in a file outside the database, and `reapply_erasures` after a restore."""
import datetime
import io
import json
import os
import threading
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.core import checks
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError

from core import erasure_ledger, personal_data
from core.models import AuditEvent, Offboarding, User

ROOT = Path(django_settings.BASE_DIR)
JOINED = datetime.datetime(2025, 7, 14, 5, 12, 9, tzinfo=datetime.timezone.utc)


@pytest.fixture
def ledger(settings, tmp_path):
    """A ledger file in a folder that does not exist yet (the program makes it), as in a fresh Docker volume."""
    path = tmp_path / "ledger" / "erasures.jsonl"
    settings.ERASURE_LEDGER_PATH = str(path)
    return path


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    call_command("reapply_erasures", *args, stdout=out, stderr=err)
    return out.getvalue(), err.getvalue()


def erase(user, officer, capture, reason="A request from the person", **extra):
    with capture(execute=True):
        return personal_data.anonymise_person(user, reason, officer, **extra)


def bring_back(user, email="pat@test.example"):
    """What a restore does to a person anonymised after the backup: the account is as it was on the night of the backup."""
    User.objects.filter(pk=user.pk).update(email=email, first_name="Pat", last_name="Rao", phone="9812345678", is_active=True)


# --- writing the ledger ----------------------------------------------------------------------------------------------

def test_anonymising_a_person_appends_one_line_with_no_personal_data(ledger, person, officer, django_capture_on_commit_callbacks):
    erase(person, officer, django_capture_on_commit_callbacks, reason="Rights request SR-2026-0007")
    [entry] = lines(ledger)
    assert set(entry) == {"at", "joined", "reason", "user_id", "v"} and entry["user_id"] == person.pk and entry["reason"] == "officer" and entry["v"] == 1
    assert entry["at"].endswith("Z") and len(entry["at"]) == 20
    text = ledger.read_text(encoding="utf-8")
    for personal in (person.email, "Pat", "SR-2026-0007", officer.email):
        assert personal not in text


def test_the_line_waits_for_the_commit_so_a_rolled_back_erasure_leaves_no_trace(ledger, person, officer):
    from django.db import transaction

    with pytest.raises(RuntimeError):
        with transaction.atomic():
            personal_data.anonymise_person(person, "A request", officer)
            raise RuntimeError("the request failed after the erasure")
    assert not ledger.exists() or not ledger.read_text(encoding="utf-8")
    person.refresh_from_db()
    assert not personal_data.is_anonymised(person)


def test_nothing_is_written_when_the_erasure_is_refused(ledger, person, officer, office, make_user, django_capture_on_commit_callbacks):
    with pytest.raises(PermissionDenied):
        erase(person, office, django_capture_on_commit_callbacks)  # office staff are not the data protection officer
    admin = make_user("admin@test.example", "super_admin")
    with pytest.raises(ValueError):
        erase(admin, officer, django_capture_on_commit_callbacks)  # the last active super admin
    with pytest.raises(ValueError):
        erase(person, officer, django_capture_on_commit_callbacks, reason="")
    assert not ledger.exists() or not ledger.read_text(encoding="utf-8")


def test_a_second_anonymising_of_the_same_person_adds_no_second_line(ledger, person, officer, django_capture_on_commit_callbacks):
    erase(person, officer, django_capture_on_commit_callbacks)
    erase(person, officer, django_capture_on_commit_callbacks)
    assert len(lines(ledger)) == 1


def test_a_rights_request_is_recorded_with_its_own_reason_code(ledger, person, officer, django_capture_on_commit_callbacks):
    erase(person, officer, django_capture_on_commit_callbacks, reason_code="rights_request")
    assert lines(ledger)[0]["reason"] == "rights_request"


def test_with_no_ledger_set_up_anonymising_works_and_writes_no_file(settings, person, officer, django_capture_on_commit_callbacks, tmp_path):
    settings.ERASURE_LEDGER_PATH = ""
    erase(person, officer, django_capture_on_commit_callbacks)
    assert personal_data.is_anonymised(User.objects.get(pk=person.pk)) and not list(tmp_path.iterdir())


def test_an_unwritable_ledger_stops_the_erasure_before_anything_changes(settings, tmp_path, person, officer):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("a file where the ledger folder should be", encoding="utf-8")
    settings.ERASURE_LEDGER_PATH = str(blocker / "erasures.jsonl")
    before = AuditEvent.objects.count()
    with pytest.raises(erasure_ledger.LedgerUnavailable, match="nothing was anonymised"):
        personal_data.anonymise_person(person, "A request", officer)
    assert not personal_data.is_anonymised(User.objects.get(pk=person.pk)) and User.objects.get(pk=person.pk).is_active
    assert AuditEvent.objects.count() == before


def test_a_failure_after_the_commit_is_logged_loudly_and_audited_not_raised(settings, tmp_path, person, officer, django_capture_on_commit_callbacks, caplog, monkeypatch):
    settings.ERASURE_LEDGER_PATH = str(tmp_path / "erasures.jsonl")
    monkeypatch.setattr(erasure_ledger, "record", lambda *a, **k: (_ for _ in ()).throw(OSError("the disk is full")))
    erase(person, officer, django_capture_on_commit_callbacks)
    assert "NOT written to the erasure ledger" in caplog.text
    assert AuditEvent.objects.filter(summary__startswith="Erasure ledger could not be written").exists()


def test_lines_added_by_many_writers_at_once_stay_whole(ledger):
    threads = [threading.Thread(target=lambda n=n: erasure_ledger.record(n + 1, JOINED, "officer")) for n in range(40)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    assert sorted(entry["user_id"] for entry in erasure_ledger.entries()) == list(range(1, 41))


# --- re-applying after a restore ---------------------------------------------------------------------------------------

def test_after_a_restore_the_person_is_anonymised_again_by_the_system_and_audited(ledger, person, officer, django_capture_on_commit_callbacks):
    erase(person, officer, django_capture_on_commit_callbacks)
    bring_back(person)  # the restored database does not know about the erasure
    assert not personal_data.is_anonymised(User.objects.get(pk=person.pk))
    out, _ = run()
    again = User.objects.get(pk=person.pk)
    assert personal_data.is_anonymised(again) and not again.is_active and again.first_name == "Former user" and again.phone == ""
    assert f"accounts {person.pk}" in out and "Anonymised again: 1" in out
    event = AuditEvent.objects.filter(action="anonymise", object_id=str(person.pk)).latest("id")
    assert event.actor is None and "Re-applied from the erasure ledger" in event.changes["reason"] and "officer" in event.changes["reason"]
    assert person.email not in str(event.changes) and Offboarding.objects.filter(user=person).exists()


def test_reapplying_adds_no_new_ledger_line_and_a_second_run_changes_nothing(ledger, person, officer, django_capture_on_commit_callbacks):
    erase(person, officer, django_capture_on_commit_callbacks)
    bring_back(person)
    before = ledger.read_text(encoding="utf-8")
    run()
    assert ledger.read_text(encoding="utf-8") == before
    audits = AuditEvent.objects.filter(action="anonymise").count()
    out, _ = run()
    assert "Anonymised again: 0" in out and "Already anonymised: 1" in out and AuditEvent.objects.filter(action="anonymise").count() == audits


def test_a_person_the_database_does_not_have_is_reported_and_skipped(ledger, person):
    erasure_ledger.record(person.pk + 500, JOINED, "officer")  # made after the backup, or another database
    out, _ = run()
    assert "Not in this database" in out and "Anonymised again: 0" in out


def test_a_reused_account_number_is_left_alone(ledger, person, officer, django_capture_on_commit_callbacks):
    """After a restore the numbering rolls back, so a new account can get the number of someone anonymised after the backup."""
    erase(person, officer, django_capture_on_commit_callbacks)
    newcomer_joined = person.date_joined + datetime.timedelta(days=40)
    User.objects.filter(pk=person.pk).update(email="newcomer@test.example", first_name="Nisha", last_name="Sen", is_active=True,
                                             date_joined=newcomer_joined)
    out, _ = run()
    assert "Anonymised again: 0" in out and f"Left alone, the number now belongs to a different account (made after a restore): 1 (accounts {person.pk})" in out
    newcomer = User.objects.get(pk=person.pk)
    assert newcomer.email == "newcomer@test.example" and not personal_data.is_anonymised(newcomer)


def test_a_number_reused_by_a_person_who_is_erased_again_is_matched_to_the_account_the_line_names(ledger, person, officer, django_capture_on_commit_callbacks):
    """The ledger holds two lines for one account number: an earlier person erased before a restore (the first line), then the person who now has
    the number (the second). Reading only the first line per number left the second person un-erased after the next restore."""
    earlier = person.date_joined - datetime.timedelta(days=400)
    erasure_ledger.record(person.pk, earlier, "officer")
    erase(person, officer, django_capture_on_commit_callbacks, reason="A request from the person")
    assert [entry["joined"] for entry in lines(ledger)] == [erasure_ledger._stamp(earlier), erasure_ledger._stamp(User.objects.get(pk=person.pk).date_joined)]
    bring_back(person)
    out, _ = run()
    assert "Anonymised again: 1" in out and "different account" not in out
    assert personal_data.is_anonymised(User.objects.get(pk=person.pk))
    assert erasure_ledger.reapply(dry_run=True)["already"] == 1 and erasure_ledger.reapply(dry_run=True)["people"] == 2


def test_a_number_whose_only_lines_name_other_accounts_is_still_left_alone(ledger, person, officer, django_capture_on_commit_callbacks):
    erasure_ledger.record(person.pk, person.date_joined - datetime.timedelta(days=400), "officer")
    erasure_ledger.record(person.pk, person.date_joined - datetime.timedelta(days=200), "rights_request")
    result = erasure_ledger.reapply()
    assert result["other_person"] == [person.pk] and result["reapplied"] == [] and result["people"] == 2
    assert not personal_data.is_anonymised(User.objects.get(pk=person.pk))


def test_the_ledger_line_records_when_the_account_was_made(ledger, person, officer, django_capture_on_commit_callbacks):
    erase(person, officer, django_capture_on_commit_callbacks)
    [entry] = lines(ledger)
    assert entry["joined"] == erasure_ledger._stamp(User.objects.get(pk=person.pk).date_joined)


def test_a_dry_run_says_who_and_changes_nothing(ledger, person, officer, django_capture_on_commit_callbacks):
    erase(person, officer, django_capture_on_commit_callbacks)
    bring_back(person)
    out, _ = run("--dry-run")
    assert "Would anonymise: 1" in out and not personal_data.is_anonymised(User.objects.get(pk=person.pk))


def test_the_last_active_super_admin_is_not_anonymised_by_the_system_either(ledger, make_user, person):
    admin = make_user("admin@test.example", "super_admin")
    erasure_ledger.record(admin.pk, admin.date_joined, "officer")
    erasure_ledger.record(person.pk, person.date_joined, "officer")
    with pytest.raises(CommandError, match="1 people could not be anonymised"):
        run()
    assert not personal_data.is_anonymised(User.objects.get(pk=admin.pk))
    assert personal_data.is_anonymised(User.objects.get(pk=person.pk))  # the others are done: one blocked person does not stop the rest


MALFORMED = [
    ("not json at all", "Line 2 is not valid JSON"),
    ('{"at":"2026-10-19T09:30:00Z","joined":"2025-07-14T05:12:09Z","reason":"officer","user_id":7}', "Line 2 must be an object with exactly these keys"),
    ('{"at":"2026-10-19T09:30:00Z","joined":"2025-07-14T05:12:09Z","reason":"officer","user_id":7,"v":1,"name":"Pat"}', "Line 2 must be an object with exactly these keys"),
    ('{"at":"2026-10-19T09:30:00Z","joined":"2025-07-14T05:12:09Z","reason":"officer","user_id":7,"v":2}', "format version"),
    ('{"at":"2026-10-19T09:30:00Z","joined":"2025-07-14T05:12:09Z","reason":"officer","user_id":"7","v":1}', "user_id must be a whole number"),
    ('{"at":"2026-10-19T09:30:00Z","joined":"2025-07-14T05:12:09Z","reason":"officer","user_id":0,"v":1}', "user_id must be a whole number"),
    ('{"at":"2026-10-19T09:30:00Z","joined":"2025-07-14T05:12:09Z","reason":"because","user_id":7,"v":1}', "reason must be one of"),
    ('{"at":"yesterday","joined":"2025-07-14T05:12:09Z","reason":"officer","user_id":7,"v":1}', "at must be a UTC time"),
    ('{"at":"2026-10-19T09:30:00Z","joined":"long ago","reason":"officer","user_id":7,"v":1}', "joined must be a UTC time"),
    ('{"at":"2026-10-19T09:30:00Z","reason":"officer","user_id":7,"v":1}', "Line 2 must be an object with exactly these keys"),  # no joined
    ('{"at":"2026-10-19T09:30:00Z","joined":"2025-07-14T05:12:09Z","reason":"officer","user_id":7,"v":', "Line 2 is not valid JSON"),  # a line cut short by a crash
    ('["a", "list"]', "Line 2 must be an object"),
]


@pytest.mark.parametrize("bad, message", MALFORMED)
def test_a_malformed_line_makes_it_refuse_and_change_nothing_even_for_the_good_lines(ledger, person, bad, message):
    erasure_ledger.record(person.pk, person.date_joined, "officer")  # line 1 is fine and would anonymise the person
    with open(ledger, "a", encoding="utf-8") as handle:
        handle.write(bad + "\n")
    with pytest.raises(CommandError, match="nothing was changed") as error:
        run()
    assert message in str(error.value)
    assert not personal_data.is_anonymised(User.objects.get(pk=person.pk))


def test_blank_lines_are_skipped_and_an_empty_or_missing_ledger_is_fine(ledger, person):
    assert erasure_ledger.entries() == []
    ledger.parent.mkdir()
    ledger.write_text("\n\n", encoding="utf-8")
    assert erasure_ledger.entries() == []
    out, _ = run()
    assert "0 lines" in out


def test_the_command_says_so_when_no_ledger_is_set_up(settings):
    settings.ERASURE_LEDGER_PATH = ""
    with pytest.raises(CommandError, match="No erasure ledger"):
        run()


def test_another_ledger_file_can_be_read_with_the_option(settings, tmp_path, person):
    settings.ERASURE_LEDGER_PATH = ""
    other = tmp_path / "other.jsonl"
    other.write_text(json.dumps({"at": "2026-10-19T09:30:00Z", "joined": erasure_ledger._stamp(person.date_joined), "reason": "officer", "user_id": person.pk, "v": 1}) + "\n", encoding="utf-8")
    run("--ledger", str(other))
    assert personal_data.is_anonymised(User.objects.get(pk=person.pk))


def test_people_anonymised_before_the_ledger_existed_can_be_added_to_it(settings, tmp_path, person, officer, django_capture_on_commit_callbacks):
    settings.ERASURE_LEDGER_PATH = ""
    erase(person, officer, django_capture_on_commit_callbacks)  # the ledger was not there yet
    path = tmp_path / "erasures.jsonl"
    settings.ERASURE_LEDGER_PATH = str(path)
    out, _ = run("--record-existing")
    [entry] = lines(path)
    when = AuditEvent.objects.get(action="anonymise", object_id=str(person.pk)).at
    assert "added for people anonymised before the ledger existed: 1" in out and entry["user_id"] == person.pk and entry["at"][:10] == when.date().isoformat()
    assert "added for people anonymised before the ledger existed: 0" in run("--record-existing")[0]


# --- the deploy check and the backup policy -------------------------------------------------------------------------

def deploy_ids():
    return [m.id for m in checks.run_checks(include_deployment_checks=True) if m.id == "fcb.W002"]


def test_the_deploy_check_warns_when_the_ledger_folder_cannot_be_written_and_creates_nothing(settings, tmp_path):
    settings.ERASURE_LEDGER_PATH = str(tmp_path / "missing-folder" / "erasures.jsonl")
    assert deploy_ids() == ["fcb.W002"] and not (tmp_path / "missing-folder").exists()
    (tmp_path / "missing-folder").mkdir()
    assert deploy_ids() == []
    settings.ERASURE_LEDGER_PATH = ""
    assert deploy_ids() == []


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="root can write anywhere")
def test_the_deploy_check_warns_for_a_read_only_folder(settings, tmp_path):
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(0o500)
    settings.ERASURE_LEDGER_PATH = str(folder / "erasures.jsonl")
    try:
        assert deploy_ids() == ["fcb.W002"]
    finally:
        folder.chmod(0o700)


def test_the_ledger_has_its_own_volume_and_the_backup_archive_does_not_hold_it():
    import yaml

    compose = yaml.safe_load((ROOT / "compose.prod.yaml").read_text(encoding="utf-8"))
    assert "ledger" in compose["volumes"] and "ledger:/data/ledger" in compose["services"]["web"]["volumes"]
    script = (ROOT / "docker" / "backup.sh").read_text(encoding="utf-8")
    assert "tar -C /data -czf - media private_media" in script and "ledger" not in script.split("tar -C /data")[1].split("\n")[0]
    code = (ROOT / "config" / "settings" / "prod.py").read_text(encoding="utf-8")
    assert '"/data/ledger/erasures.jsonl"' in code
