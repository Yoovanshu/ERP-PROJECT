"""Serve the site with Waitress, a real web server that runs on Windows, Mac and Linux. This is what the Windows app uses.

    python manage.py serve                          this computer only, http://127.0.0.1:8000
    python manage.py serve --port 8123
    python manage.py serve --host 0.0.0.0           every computer on the same network can open it

`runserver` is Django's own test server and is only for development. For a server in a data centre use Docker (`compose.prod.yaml`, Gunicorn
and Caddy). `--exit-with <process number>` makes the site stop by itself when that program ends: the launcher app uses it, so a site can
never be left running with nobody able to stop it.
"""
import os
import threading
import time

from django.core.management.base import BaseCommand, CommandError
from django.core.wsgi import get_wsgi_application

from core.process import process_is_running


def stop_when_gone(pid, every=2.0):
    """Start a background watcher that ends this whole process as soon as `pid` is no longer running."""

    def watch():
        while process_is_running(pid):
            time.sleep(every)
        os._exit(0)

    threading.Thread(target=watch, name="exit-with", daemon=True).start()


class Command(BaseCommand):
    help = "Run the site with Waitress (the web server used by the Windows app). Press Control-C to stop."

    def add_arguments(self, parser):
        parser.add_argument("--host", default=os.environ.get("FCB_HOST", "127.0.0.1"),
                            help="Address to listen on. 127.0.0.1 (the default) means this computer only; 0.0.0.0 means the whole network.")
        parser.add_argument("--port", type=int, default=int(os.environ.get("FCB_PORT", "8000")), help="Port number (default 8000).")
        parser.add_argument("--threads", type=int, default=8, help="How many requests may be handled at the same time (default 8).")
        parser.add_argument("--exit-with", type=int, default=None, metavar="PID",
                            help="Stop when the program with this process number ends.")

    def handle(self, *args, **options):
        try:
            from waitress import serve
        except ImportError as error:
            raise CommandError("Waitress is not installed. Run: python -m pip install -r requirements.txt -c requirements.lock") from error
        host, port = options["host"], options["port"]
        if options["exit_with"]:
            stop_when_gone(options["exit_with"])
        application = get_wsgi_application()
        # This only chooses the address to print. The host to listen on is the person's own option (--host).
        shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host  # nosec B104
        self.stdout.write(f"FCB-ERP is running at http://{shown}:{port}/  (press Control-C to stop)")
        self.stdout.flush()
        serve(application, host=host, port=port, threads=options["threads"], ident="FCB-ERP", clear_untrusted_proxy_headers=True)
