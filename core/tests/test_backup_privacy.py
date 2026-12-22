"""What a backup must NOT hold: signed-in sessions, and the plain text of the data when the backup is encrypted.

Runs the real docker/backup.sh against the stand-in for `docker compose` (core/tests/fake_compose.py), like test_backup_scripts.py."""
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from core.tests.test_backup_scripts import ROOT, _gnu_date, names, run, server  # noqa: F401  (server is a fixture)

pytestmark = pytest.mark.skipif(sys.platform == "win32" or not _gnu_date() or not shutil.which("bash") or not shutil.which("flock")
                                or not shutil.which("sha256sum"), reason="runs the Linux backup scripts (bash, flock and GNU date)")

needs_age = pytest.mark.skipif(not shutil.which("age") or not shutil.which("age-keygen"), reason="age is not installed")


def finished(server):
    """The backups that were completed (a failed run leaves only a *.partial folder)."""
    return [name for name in names(server, "daily") if not name.endswith(".partial")]


def dump_arguments(server):
    return (server["state"] / "dump-args").read_text(encoding="utf-8").splitlines()


def make_key(server):
    key = server["tmp"] / "private.key"
    subprocess.run(["age-keygen", "-o", str(key)], capture_output=True, check=True)
    public = next(line.split()[-1] for line in key.read_text(encoding="utf-8").splitlines() if line.startswith("# public key"))
    return key, public


def spy_on_age(server):
    """A folder to put first on PATH with an `age` that writes down what the backup folder holds at the moment it starts, then runs the real age."""
    real = shutil.which("age")
    spy = server["tmp"] / "spy"
    spy.mkdir()
    listing = server["tmp"] / "what-was-on-disk.txt"
    program = spy / "age"
    program.write_text(f'#!/bin/sh\nfor last; do :; done\nls -A "$(dirname "$last")" | sed "s/^/seen: /" >> "{listing}"\nexec "{real}" "$@"\n', encoding="utf-8")
    program.chmod(program.stat().st_mode | stat.S_IEXEC)
    return spy, listing


def test_the_database_dump_leaves_out_the_rows_of_the_session_table(server):
    assert run(server, stamp="2026-10-19-0200").returncode == 0
    arguments = dump_arguments(server)
    assert len(arguments) == 1 and "--exclude-table-data=django_session" in arguments[0].split()
    assert "-Fc" in arguments[0].split() and "--exclude-table-data=django_session" == [a for a in arguments[0].split() if "session" in a][0]  # data only: the table itself is still dumped


def test_the_manifest_says_that_sessions_are_not_in_the_backup(server):
    run(server, stamp="2026-10-19-0200")
    manifest = (server["root"] / "daily" / "2026-10-19-0200" / "MANIFEST.txt").read_text(encoding="utf-8")
    assert "django_session" in manifest and "signed-in sessions" in manifest


@needs_age
def test_with_an_age_key_the_plain_dump_and_the_plain_archive_never_exist_on_disk_not_even_for_a_moment(server):
    key, public = make_key(server)
    spy, listing = spy_on_age(server)
    done = run(server, stamp="2026-10-19-0200", BACKUP_AGE_RECIPIENT=public, PATH=f"{spy}:{__import__('os').environ['PATH']}")
    assert done.returncode == 0, done.stdout + done.stderr
    seen = listing.read_text(encoding="utf-8")
    assert seen.count("seen:") >= 0 and "database.dump\n" not in seen and "uploads.tar.gz\n" not in seen  # at the start of each age run
    assert "database.dump.age" in seen  # the spy saw the second run: the first output was already there, and it was the encrypted file
    folder = server["root"] / "daily" / "2026-10-19-0200"
    assert not [path for path in folder.iterdir() if path.name in ("database.dump", "uploads.tar.gz")]
    opened = subprocess.run(["age", "-d", "-i", str(key), str(folder / "uploads.tar.gz.age")], capture_output=True)
    assert opened.returncode == 0 and opened.stdout[:2] == b"\x1f\x8b"  # a gzip archive once opened with the private key


@needs_age
def test_a_failed_encryption_stops_the_backup_and_leaves_no_plain_copy_behind(server):
    done = run(server, stamp="2026-10-19-0200", BACKUP_AGE_RECIPIENT="not-a-real-age-recipient")
    assert done.returncode != 0 and "FAILED" in done.stdout
    assert not finished(server)
    left = list((server["root"] / "daily").glob("*.partial/*"))
    assert not [path for path in left if path.name in ("database.dump", "uploads.tar.gz")]


@needs_age
def test_a_failed_dump_with_encryption_on_is_still_reported_and_finishes_no_backup(server):
    _, public = make_key(server)
    (server["state"] / "fail_dump").write_text("", encoding="utf-8")
    done = run(server, stamp="2026-10-19-0200", BACKUP_AGE_RECIPIENT=public)
    assert done.returncode != 0 and "pg_dump did not finish" in done.stdout and not finished(server)


@needs_age
def test_an_encrypted_backup_still_restores_after_the_sessions_were_left_out(server):
    key, public = make_key(server)
    assert run(server, stamp="2026-10-19-0200", BACKUP_AGE_RECIPIENT=public).returncode == 0
    manage = server["tmp"] / "manage.sh"
    manage.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    manage.chmod(0o755)
    done = run(server, "restore.sh", str(server["root"] / "daily" / "2026-10-19-0200"), MANAGE=str(manage), BACKUP_AGE_IDENTITY=str(key))
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_backup_script_never_writes_the_plain_dump_before_encrypting_it():
    text = Path(ROOT / "docker" / "backup.sh").read_text(encoding="utf-8")
    assert "| emit database.dump" in text and "| emit uploads.tar.gz" in text
    assert '> "$PARTIAL/database.dump"' not in text and '> "$PARTIAL/uploads.tar.gz"' not in text  # the old plain redirects are gone


# --- a restore on a server that uses the limited database logins --------------------------------------------------

def restore_log(server):
    return (server["state"] / "log").read_text(encoding="utf-8").splitlines()


def owners(server):
    return (server["state"] / "owners").read_text(encoding="utf-8").splitlines()


def test_a_restore_makes_the_database_for_fcb_owner_restores_as_fcb_owner_and_gives_the_site_login_its_rights(server):
    (server["state"] / "limited_logins").write_text("", encoding="utf-8")
    assert run(server, stamp="2026-10-19-0200").returncode == 0
    manage = server["tmp"] / "manage.sh"
    manage.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    manage.chmod(0o755)
    done = run(server, "restore.sh", str(server["root"] / "daily" / "2026-10-19-0200"), MANAGE=str(manage))
    assert done.returncode == 0, done.stdout + done.stderr
    assert owners(server) == ["fcb_restore_2026_10_19 fcb_owner"]
    entries = restore_log(server)
    assert any(line.startswith("restore fcb_restore_2026_10_19 ") and line.endswith(" role fcb_owner") for line in entries)
    assert "roles /docker-entrypoint-initdb.d/10-app-roles.sh fcb_restore_2026_10_19" in entries
    assert entries.index("create fcb_restore_2026_10_19") < [i for i, line in enumerate(entries) if line.startswith("restore ")][0] < entries.index(
        "roles /docker-entrypoint-initdb.d/10-app-roles.sh fcb_restore_2026_10_19")  # made, loaded, then given its rights


def test_a_restore_on_a_server_without_the_limited_logins_is_as_it_was_before(server):
    assert run(server, stamp="2026-10-19-0200").returncode == 0
    manage = server["tmp"] / "manage.sh"
    manage.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    manage.chmod(0o755)
    assert run(server, "restore.sh", str(server["root"] / "daily" / "2026-10-19-0200"), MANAGE=str(manage)).returncode == 0
    assert owners(server) == ["fcb_restore_2026_10_19 fcb"]
    assert not any(line.startswith("roles ") or line.endswith(" role fcb_owner") for line in restore_log(server))
