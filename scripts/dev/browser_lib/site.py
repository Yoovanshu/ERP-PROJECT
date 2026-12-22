"""The copy of the site that the browser check drives: a throwaway folder with a COPY of the demo database, and a development server on a free
port. The real database, uploads and keys are never opened for writing.

    work = make_work_folder(source_db)          copy the database (SQLite's own backup, safe while the site runs) into a new temp folder
    site = Site(work, require_two_step=True)    a server that behaves like production for staff (two-step on) and does mail in the background
    site.start(); ...; site.stop()
    site.manage("run_worker", "--once")         a `manage.py` command against the same copy, as the deployment would run it
    mark = site.log_mark(); ...; site.log_since(mark)   the lines the server wrote meanwhile (the FCB-SECURITY lines are in it)

The server runs `scripts/dev/browser_lib/serve.py` with `scripts/dev/browser_lib/settings.py`. The address is `http://localhost:PORT`
(not 127.0.0.1) because a browser refuses a passkey for an IP address.
"""
import contextlib
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DEV = HERE.parent
PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")
FORGET = ("DATABASE_URL", "REDIS_URL", "EMAIL_BACKEND", "DJANGO_SETTINGS_MODULE", "SECRET_KEY", "FIELD_ENCRYPTION_KEY", "SITE_URL")
BROWSER_ARGS = ["--disable-features=ViewTransitionOnNavigation"]  # the page-to-page cross-fade can hang half way in an automated browser and then covers the page, so clicks never land
GOOGLE_DOMAIN = "fcb.example"  # the demo people all have addresses at this domain


class SourceMissing(Exception):
    """There is no database to copy. The message says what to run."""


def make_work_folder(source_db):
    """Make a new temp folder holding a consistent COPY of `source_db` (a SQLite file), a copy of the `media` and `private_media` folders beside it, and the folders
    the copy writes to. Returns its path."""
    source = Path(source_db)
    if not source.is_file():
        raise SourceMissing(f"There is no database at {source}. Run `.venv/bin/python manage.py migrate` and `manage.py seed_demo` first (or pass --source-db).")
    work = Path(tempfile.mkdtemp(prefix="fcb-browser-check-"))
    for name in ("media", "private_media", "backups", "cache", "sent-mail"):
        (work / name).mkdir()
    with contextlib.closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as origin, contextlib.closing(sqlite3.connect(str(work / "db.sqlite3"))) as copy:
        origin.backup(copy)
    for name in ("media", "private_media"):  # the uploads that sit beside the database (photos, receipts): the pages link to them, so the copy needs them too
        if (source.parent / name).is_dir():
            shutil.copytree(source.parent / name, work / name, dirs_exist_ok=True)
    shutil.copyfile(work / "db.sqlite3", work / "db.pristine.sqlite3")  # a clean copy to go back to
    return work


def free_port():
    """A port nobody listens on, chosen by the system."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def local_get(url, timeout=3):
    """The status of a GET to this computer (no proxy), or None when nothing answers."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except Exception:  # noqa: BLE001 - not up yet
        return None


class Site:
    """One development server on the copy, with the settings a check needs. `start()` and `stop()` may be called again (the log keeps growing)."""

    def __init__(self, work, require_two_step=False, async_tasks=False, google=False):
        self.work, self.require_two_step, self.async_tasks, self.google = Path(work), require_two_step, async_tasks, google
        self.port = None
        self.process = None
        self.log_path = self.work / "server.log"
        self._log = None

    @property
    def base(self):
        return f"http://localhost:{self.port}"

    def environment(self):
        """The environment of the server and of every command run against the copy. No proxy is passed on: nothing may leave this computer."""
        env = {key: value for key, value in os.environ.items() if key not in PROXY_VARIABLES + FORGET}
        env.update({
            "FCB_BROWSER_CHECK_DIR": str(self.work), "DJANGO_SETTINGS_MODULE": "browser_lib.settings", "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1",
            "PYTHONPATH": os.pathsep.join([str(ROOT), str(DEV)]), "SITE_URL": self.base, "DEMO_MODE": "1",
            "TRUSTED_PROXY_COUNT": "1",  # so each check can come from an address of its own (an X-Forwarded-For header) and locks never spill over
            "REQUIRE_TWO_STEP_FOR_STAFF": "1" if self.require_two_step else "0", "FCB_ASYNC_TASKS": "1" if self.async_tasks else "0",
            "NO_PROXY": "localhost,127.0.0.1",
        })
        if self.google:
            env.update({"GOOGLE_OIDC_CLIENT_ID": "browser-check.apps.googleusercontent.com", "GOOGLE_OIDC_CLIENT_SECRET": "browser-check-secret",
                        "GOOGLE_ALLOWED_DOMAINS": GOOGLE_DOMAIN, "FCB_BROWSER_FAKE_GOOGLE": "1"})
        return env

    def start(self, timeout=90):
        """Start the server and wait until it answers. Raises RuntimeError with the end of the log when it does not."""
        self.port = self.port or free_port()
        self._log = open(self.log_path, "ab")
        self.process = subprocess.Popen([sys.executable, str(HERE / "serve.py"), str(self.port)], cwd=ROOT, env=self.environment(),
                                        stdout=self._log, stderr=subprocess.STDOUT)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"The server stopped at once (exit {self.process.returncode}):\n{self.log_text()[-2500:]}")
            if local_get(f"{self.base}/accounts/login/") == 200:
                return self
            time.sleep(0.4)
        self.stop()
        raise RuntimeError(f"The server did not answer within {timeout} seconds:\n{self.log_text()[-2500:]}")

    def stop(self):
        """Stop the server (and wait for it). Safe to call twice."""
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
        self.process = None
        if self._log is not None:
            self._log.close()
            self._log = None

    def restart(self, fresh=False):
        """Stop and start again on the same port. `fresh=True` first puts the clean copy of the database back."""
        self.stop()
        if fresh:
            shutil.copyfile(self.work / "db.pristine.sqlite3", self.work / "db.sqlite3")
        return self.start()

    def manage(self, *args, check=True, timeout=240, stdin=None):
        """Run `manage.py ARGS` against the copy, the way the deployment would. Returns the finished process (text in `.stdout` and `.stderr`)."""
        result = subprocess.run([sys.executable, str(ROOT / "manage.py"), *args], cwd=ROOT, env=self.environment(), input=stdin, capture_output=True,
                                text=True, encoding="utf-8", timeout=timeout)
        if check and result.returncode != 0:
            raise RuntimeError(f"manage.py {' '.join(args)} failed (exit {result.returncode}):\n{result.stdout[-1500:]}\n{result.stderr[-1500:]}")
        return result

    def log_text(self):
        """Everything the server has written so far."""
        return self.log_path.read_text(encoding="utf-8", errors="replace") if self.log_path.exists() else ""

    def log_mark(self):
        """A place in the log, to ask later for what came after it."""
        return len(self.log_text())

    def log_since(self, mark):
        """The log lines written after `mark` (from `log_mark`)."""
        return self.log_text()[mark:].splitlines()

    def security_lines(self, mark=0):
        """The FCB-SECURITY lines written after `mark`."""
        return [line[line.index("FCB-SECURITY"):] for line in self.log_since(mark) if "FCB-SECURITY" in line]

    def django_setup(self):
        """Make the Django ORM usable in THIS process against the copy (the check reads and changes rows the way an operator would with a shell).

        Playwright keeps an event loop running in the thread, which Django refuses unless told otherwise; this process only ever does short
        queries, so that is told here.
        """
        os.environ.update(self.environment())
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        for folder in (str(DEV), str(ROOT)):
            if folder not in sys.path:
                sys.path.insert(0, folder)
        import django

        django.setup()
