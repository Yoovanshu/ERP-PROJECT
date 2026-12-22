"""docker/backup.sh and docker/restore.sh: the written policy (14 days, 8 weeks, 12 months), checksums, expiry that moves before it removes,
optional encryption, and a restore that goes into a new database, checks it, and switches only when told.

The scripts run for real, against a stand-in for `docker compose` (core/tests/fake_compose.py): the dates, the folders, the checksums, the
rotation and the order of the restore steps are the real ones. Only PostgreSQL and the containers are pretend. Linux with GNU date and bash.
"""
import fcntl
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings

ROOT = Path(settings.BASE_DIR)
FAKE = f"{sys.executable} {ROOT / 'core' / 'tests' / 'fake_compose.py'}"


def _gnu_date():
    try:
        return subprocess.run(["date", "-d", "2026-10-18", "+%u"], capture_output=True, text=True).stdout.strip() == "7"
    except OSError:
        return False


pytestmark = pytest.mark.skipif(sys.platform == "win32" or not _gnu_date() or not shutil.which("bash") or not shutil.which("flock")
                                or not shutil.which("sha256sum"), reason="runs the Linux backup scripts (bash, flock and GNU date)")


@pytest.fixture
def server(tmp_path):
    """The pretend server: a state folder with a dump, some uploads and a ledger, an empty .env, and a place for backups."""
    state = tmp_path / "state"
    (state / "uploads" / "media").mkdir(parents=True)
    (state / "uploads" / "private_media" / "2026" / "10").mkdir(parents=True)
    (state / "uploads" / "media" / "photo.jpg").write_bytes(b"photo")
    (state / "uploads" / "private_media" / "2026" / "10" / "letter.pdf").write_bytes(b"letter")
    (state / "dump.bin").write_bytes(b"the database " * 100)
    (tmp_path / "env").write_text("", encoding="utf-8")
    return {"state": state, "root": tmp_path / "backups", "tmp": tmp_path}


def run(server, script="backup.sh", *args, stamp=None, **env):
    """Run a script with the pretend docker. Returns the finished process (output as text)."""
    full = {**os.environ, "COMPOSE": FAKE, "FAKE_COMPOSE_STATE": str(server["state"]), "BACKUP_ROOT": str(server["root"]), "ENV_FILE": str(server["tmp"] / "env")}
    for name in ("KEEP_DAILY", "KEEP_WEEKLY", "KEEP_MONTHLY", "BACKUP_PRUNE", "BACKUP_AGE_RECIPIENT", "BACKUP_GPG_RECIPIENT", "BACKUP_STAMP", "MANAGE"):
        full.pop(name, None)
    if stamp:
        full["BACKUP_STAMP"] = stamp
    full.update(env)
    return subprocess.run(["bash", str(ROOT / "docker" / script), *args], capture_output=True, text=True, env=full, cwd=server["tmp"])


def names(server, kind):
    folder = server["root"] / kind
    return sorted(path.name for path in folder.iterdir() if not path.name.startswith(".")) if folder.is_dir() else []


def log(server):
    path = server["state"] / "log"
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


# --- one backup ------------------------------------------------------------------------------------------------------

def test_a_backup_holds_the_dump_the_uploads_a_manifest_and_checksums_that_match_and_only_its_owner_can_read_it(server):
    done = run(server, stamp="2026-10-19-0200")
    assert done.returncode == 0, done.stdout + done.stderr
    folder = server["root"] / "daily" / "2026-10-19-0200"
    assert sorted(path.name for path in folder.iterdir()) == ["MANIFEST.txt", "SHA256SUMS", "database.dump", "uploads.tar.gz"]
    assert subprocess.run(["sha256sum", "--check", "--quiet", "SHA256SUMS"], cwd=folder).returncode == 0
    assert (folder / "database.dump").read_bytes().startswith(b"PGDMP") and "2026-10-19-0200" in (folder / "MANIFEST.txt").read_text(encoding="utf-8")
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in folder.iterdir())
    assert not list((server["root"] / "daily").glob("*.partial"))


def test_the_uploads_archive_holds_the_two_folders_and_nothing_else(server):
    import tarfile

    (server["state"] / "ledger.jsonl").write_text('{"v":1}\n', encoding="utf-8")
    run(server, stamp="2026-10-19-0200")
    with tarfile.open(server["root"] / "daily" / "2026-10-19-0200" / "uploads.tar.gz") as archive:
        members = archive.getnames()
    assert "media/photo.jpg" in members and "private_media/2026/10/letter.pdf" in members
    assert not [name for name in members if "ledger" in name or name.endswith(".jsonl")]  # the ledger is NOT in the backup


def test_a_sunday_is_also_kept_as_a_weekly_backup_and_the_first_of_the_month_as_a_monthly_one(server):
    run(server, stamp="2026-10-17-0200")  # a Saturday
    assert (names(server, "weekly"), names(server, "monthly")) == ([], [])
    run(server, stamp="2026-10-18-0200")  # a Sunday
    assert (names(server, "weekly"), names(server, "monthly")) == (["2026-10-18-0200"], [])
    run(server, stamp="2026-10-01-0200")  # the 1st (a Thursday)
    assert names(server, "monthly") == ["2026-10-01-0200"]
    run(server, stamp="2026-11-01-0200")  # a Sunday and the 1st
    assert "2026-11-01-0200" in names(server, "weekly") and "2026-11-01-0200" in names(server, "monthly")


def test_the_weekly_and_monthly_copies_are_hard_links_that_cost_no_extra_space(server):
    run(server, stamp="2026-11-01-0200")
    daily = server["root"] / "daily" / "2026-11-01-0200" / "database.dump"
    assert daily.stat().st_nlink == 3 and daily.samefile(server["root"] / "weekly" / "2026-11-01-0200" / "database.dump")


# --- the policy ---------------------------------------------------------------------------------------------------------

def days(first, last):
    import datetime

    day = datetime.date.fromisoformat(first)
    while day <= datetime.date.fromisoformat(last):
        yield day.isoformat()
        day += datetime.timedelta(days=1)


def test_old_backups_are_moved_not_removed_the_newest_of_each_kind_stays_and_nothing_is_lost(server):
    for day in days("2026-09-20", "2026-10-25"):
        assert run(server, stamp=f"{day}-0200", KEEP_DAILY="5", KEEP_WEEKLY="2", KEEP_MONTHLY="1").returncode == 0
    daily, weekly, monthly = names(server, "daily"), names(server, "weekly"), names(server, "monthly")
    assert [name[:10] for name in daily] == list(days("2026-10-21", "2026-10-25"))  # kept 5 days: the 21st to the 25th
    assert [name[:10] for name in weekly] == ["2026-10-18", "2026-10-25"]  # two weeks: Sunday the 18th and the 25th (the 11th is 14 days back: out)
    assert [name[:10] for name in monthly] == ["2026-10-01"]  # one month; the 1st of October stays (a 1st is not older than its month)
    expired_daily = names(server, "expired/daily")
    assert expired_daily and set(expired_daily) | set(daily) == {f"{day}-0200" for day in days("2026-09-20", "2026-10-25")}
    assert "2026-09-20-0200" in expired_daily and all((server["root"] / "expired" / "daily" / name / "SHA256SUMS").exists() for name in expired_daily)
    assert "2026-10-11-0200" in names(server, "expired/weekly") and not names(server, "expired/monthly") == ["2026-10-01-0200"]


def test_the_default_policy_is_14_days_8_weeks_and_12_months(server):
    for day in days("2026-08-01", "2026-10-19"):
        run(server, stamp=f"{day}-0200")
    assert [name[:10] for name in names(server, "daily")] == list(days("2026-10-06", "2026-10-19"))  # 14 days
    assert [name[:10] for name in names(server, "weekly")] == ["2026-08-30", "2026-09-06", "2026-09-13", "2026-09-20", "2026-09-27", "2026-10-04", "2026-10-11", "2026-10-18"]  # 8 Sundays
    assert [name[:10] for name in names(server, "monthly")] == ["2026-08-01", "2026-09-01", "2026-10-01"]  # all within 12 months


def test_a_policy_of_zero_still_keeps_the_newest_copy(server):
    for day in ("2026-10-10", "2026-10-11", "2026-10-12"):
        run(server, stamp=f"{day}-0200", KEEP_DAILY="0")
    assert names(server, "daily") == ["2026-10-12-0200"] and len(names(server, "expired/daily")) == 2


def test_pruning_removes_what_is_outside_the_policy_only_when_asked_and_leaves_the_expired_folder_alone(server):
    for day in days("2026-10-10", "2026-10-14"):
        run(server, stamp=f"{day}-0200", KEEP_DAILY="2")  # moved: nothing removed
    assert names(server, "expired/daily") == ["2026-10-10-0200", "2026-10-11-0200", "2026-10-12-0200"]  # two days are kept: the 13th and the 14th
    done = run(server, stamp="2026-10-15-0200", KEEP_DAILY="2", BACKUP_PRUNE="1")
    assert "Removed the daily backup 2026-10-13-0200" in done.stdout
    assert names(server, "daily") == ["2026-10-14-0200", "2026-10-15-0200"]  # the 13th was removed, not moved
    assert names(server, "expired/daily") == ["2026-10-10-0200", "2026-10-11-0200", "2026-10-12-0200"]  # what had been moved earlier is never touched by the script


def test_the_settings_can_come_from_the_env_file_and_the_environment_wins(server):
    (server["tmp"] / "env").write_text('KEEP_DAILY=2  # days\nBACKUP_PRUNE="1"\nOTHER=1\n', encoding="utf-8")
    for day in days("2026-10-10", "2026-10-13"):
        run(server, stamp=f"{day}-0200")
    assert names(server, "daily") == ["2026-10-12-0200", "2026-10-13-0200"] and not names(server, "expired/daily")  # kept 2 days, pruned
    run(server, stamp="2026-10-14-0200", KEEP_DAILY="9")  # the environment beats the file
    assert len(names(server, "daily")) == 3


@pytest.mark.parametrize("name", ["KEEP_DAILY", "KEEP_WEEKLY", "KEEP_MONTHLY"])
def test_a_policy_that_is_not_a_whole_number_is_refused_before_anything_is_made(server, name):
    done = run(server, stamp="2026-10-19-0200", **{name: "two weeks"})
    assert done.returncode != 0 and "must be whole numbers" in done.stdout and not names(server, "daily")


# --- failures ---------------------------------------------------------------------------------------------------------------

def test_a_failed_dump_leaves_no_finished_backup_and_says_where_the_unfinished_files_are(server):
    (server["state"] / "fail_dump").write_text("", encoding="utf-8")
    done = run(server, stamp="2026-10-19-0200")
    assert done.returncode != 0 and "pg_dump did not finish" in done.stdout
    assert names(server, "daily") == ["2026-10-19-0200.partial"]  # kept for the server team to look at, never counted as a backup
    (server["state"] / "fail_dump").unlink()
    assert run(server, stamp="2026-10-20-0200").returncode == 0 and "2026-10-19-0200.partial" in names(server, "daily")


def test_a_web_container_that_is_down_fails_the_backup_instead_of_saving_an_empty_uploads_archive(server):
    (server["state"] / "web_down").write_text("", encoding="utf-8")
    done = run(server, stamp="2026-10-19-0200")
    assert done.returncode != 0 and "Is the web container running" in done.stdout
    assert names(server, "daily") == ["2026-10-19-0200.partial"]


def test_a_second_backup_with_the_same_stamp_and_a_backup_that_is_already_running_are_refused(server):
    assert run(server, stamp="2026-10-19-0200").returncode == 0
    again = run(server, stamp="2026-10-19-0200")
    assert again.returncode != 0 and "already exists" in again.stdout
    server["root"].mkdir(exist_ok=True)
    with open(server["root"] / ".backup.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        busy = run(server, stamp="2026-10-20-0200")
    assert busy.returncode != 0 and "Another backup is running" in busy.stdout


# --- the erasure ledger ------------------------------------------------------------------------------------------------------

def test_a_dated_copy_of_the_ledger_is_kept_next_to_the_backups_only_when_it_changed(server):
    run(server, stamp="2026-10-19-0200")
    assert names(server, "ledger") == []  # nothing in the ledger yet
    (server["state"] / "ledger.jsonl").write_text('{"v":1,"user_id":4}\n', encoding="utf-8")
    run(server, stamp="2026-10-20-0200")
    run(server, stamp="2026-10-21-0200")
    assert names(server, "ledger") == ["erasures-2026-10-20-0200.jsonl"]  # the unchanged ledger on the 21st made no second copy
    with open(server["state"] / "ledger.jsonl", "a", encoding="utf-8") as handle:
        handle.write('{"v":1,"user_id":9}\n')
    run(server, stamp="2026-10-22-0200")
    assert names(server, "ledger") == ["erasures-2026-10-20-0200.jsonl", "erasures-2026-10-22-0200.jsonl"]
    assert (server["root"] / "ledger" / "erasures-2026-10-22-0200.jsonl").read_text(encoding="utf-8").count("\n") == 2


# --- encryption ---------------------------------------------------------------------------------------------------------------

@pytest.mark.skipif(not shutil.which("age") or not shutil.which("age-keygen"), reason="age is not installed")
def test_with_an_age_key_the_files_are_encrypted_the_plain_copies_are_gone_and_only_the_private_key_opens_them(server):
    key = server["tmp"] / "private.key"
    subprocess.run(["age-keygen", "-o", str(key)], capture_output=True, check=True)
    public = next(line.split()[-1] for line in key.read_text(encoding="utf-8").splitlines() if line.startswith("# public key"))
    assert run(server, stamp="2026-10-19-0200", BACKUP_AGE_RECIPIENT=public).returncode == 0
    folder = server["root"] / "daily" / "2026-10-19-0200"
    assert sorted(path.name for path in folder.iterdir()) == ["MANIFEST.txt", "SHA256SUMS", "database.dump.age", "uploads.tar.gz.age"]
    assert b"PGDMP" not in (folder / "database.dump.age").read_bytes()
    assert subprocess.run(["sha256sum", "--check", "--quiet", "SHA256SUMS"], cwd=folder).returncode == 0
    opened = subprocess.run(["age", "-d", "-i", str(key), str(folder / "database.dump.age")], capture_output=True)
    assert opened.stdout.startswith(b"PGDMP")


def test_both_kinds_of_key_at_once_are_refused_before_anything_is_made(server):
    both = run(server, stamp="2026-10-19-0200", BACKUP_AGE_RECIPIENT="age1abc", BACKUP_GPG_RECIPIENT="me@example.org")
    assert both.returncode != 0 and "not both" in both.stdout and not names(server, "daily")


# --- restoring --------------------------------------------------------------------------------------------------------------

@pytest.fixture
def backup(server):
    run(server, stamp="2026-10-19-0200")
    (server["state"] / "manage-log").write_text("", encoding="utf-8")
    manage = server["tmp"] / "manage.sh"
    manage.write_text(f'#!/bin/sh\necho "$RESTORE_DB $*" >> "{server["state"] / "manage-log"}"\n[ -z "$FAIL_MANAGE" ] || [ "$1" != "$FAIL_MANAGE" ]\n', encoding="utf-8")
    manage.chmod(0o755)
    return server["root"] / "daily" / "2026-10-19-0200", str(manage)


def manage_log(server):
    return (server["state"] / "manage-log").read_text(encoding="utf-8").splitlines()


def test_a_restore_makes_a_new_database_loads_the_dump_migrates_reapplies_the_erasures_and_checks_the_audit_log_in_that_order(server, backup):
    folder, manage = backup
    done = run(server, "restore.sh", str(folder), MANAGE=manage)
    assert done.returncode == 0, done.stdout + done.stderr
    assert log(server)[:2] == ["create fcb_restore_2026_10_19", "restore fcb_restore_2026_10_19 " + str(len(b"PGDMP" + b"the database " * 100))]
    assert manage_log(server) == ["fcb_restore_2026_10_19 migrate --noinput", "fcb_restore_2026_10_19 reapply_erasures", "fcb_restore_2026_10_19 verify_audit_log"]
    assert "accounts: 3" in done.stdout and "audit events: 6" in done.stdout and "Nothing live was changed" in done.stdout
    assert "fcb" in (server["state"] / "databases").read_text(encoding="utf-8").split() and not [line for line in log(server) if line.startswith(("rename", "stop"))]


def test_a_restore_never_goes_over_an_existing_database_and_refuses_a_name_that_could_carry_sql(server, backup):
    folder, manage = backup
    assert run(server, "restore.sh", str(folder), "--into", "fcb_drill", MANAGE=manage).returncode == 0
    again = run(server, "restore.sh", str(folder), "--into", "fcb_drill", MANAGE=manage)
    assert again.returncode != 0 and "exists already" in again.stdout
    live = run(server, "restore.sh", str(folder), "--into", "fcb", MANAGE=manage)
    assert live.returncode != 0 and "exists already" in live.stdout  # the live database cannot be a target
    for bad in ("x; drop database fcb", "Fcb", "9db", "a" * 60):
        refused = run(server, "restore.sh", str(folder), "--into", bad, MANAGE=manage)
        assert refused.returncode != 0 and "lower-case letters" in refused.stdout, bad
    assert "drop" not in " ".join(log(server)).lower()


def test_a_damaged_or_changed_backup_is_refused_before_a_database_is_made(server, backup):
    folder, manage = backup
    with open(folder / "MANIFEST.txt", "a", encoding="utf-8") as handle:
        handle.write("changed\n")
    done = run(server, "restore.sh", str(folder), MANAGE=manage)
    assert done.returncode != 0 and "checksum does not match" in done.stdout and not log(server)


def test_a_folder_that_is_not_a_backup_and_a_missing_argument_are_refused(server, backup):
    _, manage = backup
    assert "holds no database.dump" in run(server, "restore.sh", str(server["tmp"]), MANAGE=manage).stdout
    assert "Say which backup" in run(server, "restore.sh", MANAGE=manage).stdout


def test_a_failing_load_or_a_broken_audit_chain_stops_the_restore_with_a_clear_message_and_no_done_line(server, backup):
    folder, manage = backup
    (server["state"] / "fail_restore").write_text("", encoding="utf-8")
    failed = run(server, "restore.sh", str(folder), "--into", "fcb_a", MANAGE=manage)
    assert failed.returncode != 0 and "pg_restore stopped" in failed.stdout and "Done" not in failed.stdout and not manage_log(server)
    (server["state"] / "fail_restore").unlink()
    broken = run(server, "restore.sh", str(folder), "--into", "fcb_b", MANAGE=manage, FAIL_MANAGE="verify_audit_log")
    assert broken.returncode != 0 and "audit log of the restored database is not intact" in broken.stdout and "Done" not in broken.stdout


def test_a_restore_with_uploads_puts_the_files_back_before_the_erasures_are_applied_and_keeps_existing_files(server, backup):
    folder, manage = backup
    done = run(server, "restore.sh", str(folder), "--uploads", MANAGE=manage)
    assert done.returncode == 0
    command = [line for line in log(server) if line.startswith("run ")][0]
    assert "--skip-old-files" in command  # additive: a file that exists is kept
    # the archive is streamed in through standard input, not mounted: a backup is mode 600 and the web container runs as another user
    assert " -v " not in command and command.endswith(f"<stdin {(folder / 'uploads.tar.gz').stat().st_size} bytes")
    assert done.stdout.index("Putting the uploaded files back") < done.stdout.index("4. Anonymising again")


@pytest.mark.skipif(not shutil.which("age") or not shutil.which("age-keygen"), reason="age is not installed")
def test_an_encrypted_backup_needs_the_private_key_and_the_decrypted_copies_do_not_stay_behind(server):
    key = server["tmp"] / "private.key"
    subprocess.run(["age-keygen", "-o", str(key)], capture_output=True, check=True)
    public = next(line.split()[-1] for line in key.read_text(encoding="utf-8").splitlines() if line.startswith("# public key"))
    run(server, stamp="2026-10-19-0200", BACKUP_AGE_RECIPIENT=public)
    folder = server["root"] / "daily" / "2026-10-19-0200"
    manage = server["tmp"] / "manage.sh"
    manage.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    manage.chmod(0o755)
    without = run(server, "restore.sh", str(folder), MANAGE=str(manage))
    assert without.returncode != 0 and "BACKUP_AGE_IDENTITY" in without.stdout and not log(server)
    temp = server["tmp"] / "scratch"
    temp.mkdir()
    done = run(server, "restore.sh", str(folder), MANAGE=str(manage), BACKUP_AGE_IDENTITY=str(key), TMPDIR=str(temp))
    assert done.returncode == 0, done.stdout + done.stderr
    assert not list(temp.iterdir())  # the decrypted dump and uploads were removed at the end
    assert log(server)[1].startswith("restore fcb_restore_2026_10_19 ")


def test_switching_stops_the_site_closes_connections_keeps_the_old_database_under_a_new_name_and_starts_again(server, backup):
    folder, manage = backup
    run(server, "restore.sh", str(folder), MANAGE=manage)
    (server["state"] / "log").write_text("", encoding="utf-8")
    done = run(server, "restore.sh", "--switch", "fcb_restore_2026_10_19")
    assert done.returncode == 0, done.stdout + done.stderr
    steps = log(server)
    assert steps[0] == "stop jobs worker web pgbouncer" and steps[1] == "terminate"
    assert steps[2].startswith("rename fcb fcb_before_") and steps[3] == "rename fcb_restore_2026_10_19 fcb" and steps[4] == "start pgbouncer web worker jobs"
    databases = (server["state"] / "databases").read_text(encoding="utf-8").split()
    assert "fcb" in databases and any(name.startswith("fcb_before_") for name in databases) and "fcb_restore_2026_10_19" not in databases
    assert "nothing was deleted" in done.stdout


def test_switching_needs_a_name_that_exists_and_never_acts_on_a_restore_by_itself(server, backup):
    folder, manage = backup
    assert "Say which database" in run(server, "restore.sh", "--switch").stdout
    missing = run(server, "restore.sh", "--switch", "nothere")
    assert missing.returncode != 0 and "no database called nothere" in missing.stdout and not [line for line in log(server) if line.startswith(("stop", "rename"))]
    run(server, "restore.sh", str(folder), MANAGE=manage)
    assert not [line for line in log(server) if line.startswith(("stop", "rename", "start"))]  # a plain restore never touches the live site
