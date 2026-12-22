"""Standalone mode (the Windows app, or any single computer): keys, data folder, prepare_site, backup, serve, runscript.

These tests run on every system, Windows included (the GitHub check runs them there), so they use only Python and the project's own
commands, never a shell. Each one works in a throwaway data folder and never touches the real database.
"""
import base64
import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from contextlib import closing
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection

from core import backup
from core.process import process_is_running

ROOT = Path(django_settings.BASE_DIR)


def standalone_env(data_dir, **extra):
    env = {key: value for key, value in os.environ.items() if key not in ("DATABASE_URL", "DEMO_MODE", "SECRET_KEY", "FIELD_ENCRYPTION_KEY", "FCB_HOST")}
    env.update(DJANGO_SETTINGS_MODULE="config.settings.standalone", FCB_DATA_DIR=str(data_dir))
    env.update(extra)
    return env


def manage(data_dir, *args, **extra):
    return subprocess.run([sys.executable, "manage.py", *args], cwd=ROOT, env=standalone_env(data_dir, **extra), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=600)


def free_port():
    with closing(socket.socket()) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def fetch(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except OSError:
        return None


# --- runscript and the process check -------------------------------------------------------------------------------

def test_runscript_runs_a_script_with_django_ready(tmp_path, capsys):
    script = tmp_path / "hello.py"
    script.write_text("from django.conf import settings\nprint('ready', settings.TIME_ZONE)\n", encoding="utf-8")
    call_command("runscript", str(script))
    assert "ready Asia/Kolkata" in capsys.readouterr().out


def test_runscript_says_so_when_the_script_does_not_exist():
    with pytest.raises(CommandError, match="no script"):
        call_command("runscript", "scripts/dev/does-not-exist.py")


def test_the_process_check_knows_a_running_program_from_a_finished_one():
    assert process_is_running(os.getpid())
    finished = subprocess.Popen([sys.executable, "-c", "pass"])
    finished.wait()
    time.sleep(0.2)
    assert not process_is_running(finished.pid)


# --- keys and the data folder --------------------------------------------------------------------------------------

PRINT_KEYS = ("import django, json; django.setup(); from django.conf import settings as s; "
              "print(json.dumps([s.SECRET_KEY, s.FIELD_ENCRYPTION_KEY, str(s.DATABASES['default']['NAME']), str(s.MEDIA_ROOT), str(s.BACKUP_DIR)]))")


def keys_in(data_dir):
    result = subprocess.run([sys.executable, "-c", PRINT_KEYS],
                            cwd=ROOT, env=standalone_env(data_dir), capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_the_keys_are_made_once_kept_in_the_data_folder_and_the_same_every_start(tmp_path):
    data = tmp_path / "data"
    first = keys_in(data)
    assert (data / "secret_key.txt").is_file() and (data / "field_encryption_key.txt").is_file()
    assert first[0] != first[1] and len(first[0]) >= 50
    assert keys_in(data)[:2] == first[:2]
    assert Path(first[2]) == data / "db.sqlite3" and Path(first[3]) == data / "media" and Path(first[4]) == data / "backups"


def test_a_database_made_in_development_mode_keeps_its_old_encryption_key(tmp_path):
    """The development key was worked out from the default development secret. A database made then must still be readable."""
    data = tmp_path / "data"
    data.mkdir()
    sqlite3.connect(str(data / "db.sqlite3")).close()  # an existing database, and no key file yet
    old = base64.urlsafe_b64encode(hashlib.sha256(b"dev-only-insecure-key-change-me-in-production").digest()).decode()
    assert keys_in(data)[1] == old


def test_two_sites_on_one_computer_do_not_share_sign_in_cookies(tmp_path):
    result = subprocess.run([sys.executable, "-c", "import django; django.setup(); from django.conf import settings as s; print(s.SESSION_COOKIE_NAME, s.CSRF_COOKIE_NAME)"],
                            cwd=ROOT, env=standalone_env(tmp_path / "data"), capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert result.stdout.split() == ["fcb_sessionid", "fcb_csrftoken"], result.stderr


# --- backup --------------------------------------------------------------------------------------------------------

sqlite_only = pytest.mark.skipif(connection.vendor != "sqlite", reason="the standalone backup zip is for SQLite only; PostgreSQL is backed up with docker/backup.sh")


@sqlite_only
@pytest.mark.django_db(transaction=True)
def test_a_backup_zip_holds_the_database_the_uploads_and_a_how_to_restore_note(tmp_path, settings):
    from core.models import User

    User.objects.create_user(email="kept@fcb.example", password="x" * 12)
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "private"
    (settings.PRIVATE_MEDIA_ROOT / "2026" / "10").mkdir(parents=True)
    (settings.PRIVATE_MEDIA_ROOT / "2026" / "10" / "receipt.pdf").write_bytes(b"%PDF-1.4 receipt")
    path = backup.make_archive(tmp_path / "out", label="test")
    assert path.parent == tmp_path / "out" and path.name.startswith("fcb-erp-test-") and path.suffix == ".zip"
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        assert {"db.sqlite3", "README.txt", "private_media/2026/10/receipt.pdf"} <= names
        archive.extract("db.sqlite3", tmp_path / "unzipped")
    with closing(sqlite3.connect(str(tmp_path / "unzipped" / "db.sqlite3"))) as copy:
        assert copy.execute("select count(*) from core_user where email = 'kept@fcb.example'").fetchone() == (1,)


@sqlite_only
@pytest.mark.django_db(transaction=True)
def test_two_backups_in_the_same_second_never_overwrite_each_other(tmp_path):
    first = backup.make_archive(tmp_path, label="same")
    second = backup.make_archive(tmp_path, label="same")
    assert first != second and first.exists() and second.exists()


def test_the_age_of_the_newest_backup(tmp_path):
    assert backup.latest_backup_age_hours(tmp_path) is None
    (tmp_path / "fcb-erp-backup-x.zip").write_bytes(b"zip")
    assert 0 <= backup.latest_backup_age_hours(tmp_path) < 0.1


# --- prepare_site, serve: a whole standalone site, started and stopped ---------------------------------------------

def test_a_new_data_folder_is_prepared_and_a_site_started_from_it_answers_and_stops_with_its_parent(tmp_path):
    data = tmp_path / "data"
    done = manage(data, "prepare_site", DEMO_MODE="1")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "The site is ready" in done.stdout
    assert (data / "db.sqlite3").is_file() and (data / "secret_key.txt").is_file()
    assert "before-update" not in done.stdout  # a brand new database has nothing to protect
    assert not (data / "backups").exists() or not list((data / "backups").glob("*"))

    # Running it again changes nothing and makes no backup (no update is waiting).
    again = manage(data, "prepare_site", DEMO_MODE="1")
    assert again.returncode == 0 and "A copy of the data was saved" not in again.stdout

    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])  # stands in for the launcher app
    port = free_port()
    log = open(tmp_path / "server.log", "wb")
    server = subprocess.Popen([sys.executable, "manage.py", "serve", "--port", str(port), "--exit-with", str(parent.pid)], cwd=ROOT,
                              env=standalone_env(data, DEMO_MODE="1"), stdout=log, stderr=subprocess.STDOUT)
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.time() + 90
        while time.time() < deadline and fetch(base + "/accounts/login/") != 200:
            assert server.poll() is None, (tmp_path / "server.log").read_text(errors="replace")
            time.sleep(0.5)
        assert fetch(base + "/accounts/login/") == 200
        assert fetch(base + "/") == 200
        assert fetch(base + "/static/ui/css/base.css") == 200  # static files without a collectstatic step
        assert fetch(base + "/this-page-does-not-exist/") == 404
        parent.kill()  # the "app" disappears: the site must stop by itself
        parent.wait()
        assert server.wait(timeout=30) == 0
    finally:
        for process in (server, parent):
            if process.poll() is None:
                process.kill()
        log.close()


def test_an_update_waiting_on_a_used_database_makes_a_backup_first(tmp_path):
    data = tmp_path / "data"
    older = manage(data, "migrate", "services", "0001", "--noinput", "-v", "0")  # a database as an older version of the program left it
    assert older.returncode == 0, older.stderr
    done = manage(data, "prepare_site")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "A copy of the data was saved first" in done.stdout
    zips = list((data / "backups").glob("fcb-erp-before-update-*.zip"))
    assert len(zips) == 1 and zipfile.is_zipfile(zips[0])
    assert "The site is ready" in done.stdout


def test_the_backup_command_makes_a_zip_in_the_folder_it_is_given(tmp_path):
    data = tmp_path / "data"
    assert manage(data, "prepare_site").returncode == 0
    out = tmp_path / "usb"
    out.mkdir()
    done = manage(data, "backup", "--to", str(out))
    assert done.returncode == 0, done.stdout + done.stderr
    zips = list(out.glob("fcb-erp-backup-*.zip"))
    assert len(zips) == 1
    with zipfile.ZipFile(zips[0]) as archive:
        assert {"db.sqlite3", "secret_key.txt", "field_encryption_key.txt", "README.txt"} <= set(archive.namelist())


# --- the PDF engine check ------------------------------------------------------------------------------------------

def test_the_pdf_check_says_yes_when_pdfs_can_be_made_and_no_when_they_cannot(monkeypatch, capsys):
    from io import StringIO

    from modules.services import services

    out = StringIO()
    monkeypatch.setattr("core.management.commands.check_pdf.pdf_bytes", lambda html: b"%PDF-1.7 fake")
    call_command("check_pdf", stdout=out)
    assert "works" in out.getvalue()

    def missing(html):
        raise services.PdfEngineMissing("not installed")

    monkeypatch.setattr("core.management.commands.check_pdf.pdf_bytes", missing)
    with pytest.raises(CommandError, match="not installed"):
        call_command("check_pdf")
