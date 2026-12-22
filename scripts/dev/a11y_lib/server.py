"""Start the site on a free port with a COPY of the demo database, then stop it. The real database is only read."""
import contextlib
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # the project folder (found from this file, never written as a path)


def free_port():
    with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def copy_database(destination):
    """Copy db.sqlite3 with SQLite's own backup call, so a database that is open elsewhere is still copied whole."""
    source = ROOT / "db.sqlite3"
    if not source.exists():
        raise SystemExit("db.sqlite3 not found. Run `python manage.py migrate` and `python manage.py seed_demo` first.")
    with contextlib.closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as src, contextlib.closing(sqlite3.connect(destination)) as dst:
        src.backup(dst)


def wait_until_up(url, process, seconds=60):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if process.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url + "/accounts/login/", timeout=3) as response:
                if response.status == 200:
                    return True
        except Exception:  # noqa: BLE001 - not up yet
            time.sleep(0.5)
    return False


@contextlib.contextmanager
def own_server(extra_env=None):
    """Run `manage.py runserver` on a copy of the database; yield its address. `extra_env` sets settings for this server only."""
    with tempfile.TemporaryDirectory(prefix="fcb-a11y-") as scratch:
        database = Path(scratch) / "db.sqlite3"
        copy_database(database)
        port = free_port()
        environment = dict(os.environ, DATABASE_URL=f"sqlite:///{database}", **(extra_env or {}))
        log = Path(scratch) / "server.log"
        with open(log, "w", encoding="utf-8") as handle:
            process = subprocess.Popen([sys.executable, "manage.py", "runserver", f"127.0.0.1:{port}", "--noreload"],
                                       cwd=ROOT, env=environment, stdout=handle, stderr=subprocess.STDOUT)
            base = f"http://127.0.0.1:{port}"
            try:
                if not wait_until_up(base, process):
                    raise SystemExit("The site did not start:\n" + log.read_text(encoding="utf-8")[-1500:])
                yield base
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
