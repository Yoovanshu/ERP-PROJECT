"""Gunicorn settings for the web container (docker/Dockerfile runs `gunicorn --config docker/gunicorn.conf.py config.wsgi:application`).

Every number can be changed in `.env` without touching this file:

    WEB_CONCURRENCY          worker processes. Default: 2 x the number of CPUs + 1, but never more than WEB_MAX_WORKERS (16), so a big
                             host does not start a hundred processes in one container. With several web containers, divide the work
                             between them (3 containers x 5 workers is better use of memory than 1 x 15 if the host has the room).
    GUNICORN_THREADS         threads per worker (default 4). The worker class is gthread: while one thread waits for the database or Redis
                             the others serve people, so one process handles several requests at once. Total requests in flight for one
                             container = workers x threads.
    GUNICORN_TIMEOUT         seconds a request may take before the worker is killed and replaced (default 60: the slowest page is an Excel export).
    GUNICORN_GRACEFUL_TIMEOUT  seconds a worker gets to finish its requests when it is asked to stop (default 30).
    GUNICORN_MAX_REQUESTS    a worker is replaced after this many requests (default 1000), plus a random 0 to GUNICORN_MAX_REQUESTS_JITTER
                             more (default 100) so the workers do not all restart at the same moment. It keeps a slow memory leak from growing.

The access log is OFF: Caddy in front writes one line per request, with the address, and two logs of the same thing only double the volume.
Gunicorn's own messages (a worker started, a worker killed for being slow) go to standard error as JSON, like the application's own log
(core/logging.py), and from there to journald. Nothing here writes a file except the workers' heartbeat files, which go to memory (/dev/shm); Gunicorn's management socket is switched off.
Nothing is kept on the container's own disk, so several of these containers can run behind Caddy (docker compose up -d --scale web=3).
"""
import os
import sys
from pathlib import Path

# The project folder, so the JSON log formatter in core/logging.py can be found before Django has started.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _whole_number(name, default):
    """The environment variable `name` as a whole number above zero (a blank or bad value uses `default`)."""
    try:
        value = int(os.environ.get(name) or default)
    except ValueError:
        return default
    return value if value > 0 else default


def _cpus():
    """CPUs this container may use. The affinity list honours `docker run --cpuset-cpus`; a CPU quota (`--cpus`) is not visible from here."""
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:  # not Linux
        return os.cpu_count() or 1


bind = os.environ.get("GUNICORN_BIND") or "0.0.0.0:8000"
workers = _whole_number("WEB_CONCURRENCY", min(2 * _cpus() + 1, _whole_number("WEB_MAX_WORKERS", 16)))
worker_class = "gthread"
threads = _whole_number("GUNICORN_THREADS", 4)
timeout = _whole_number("GUNICORN_TIMEOUT", 60)
graceful_timeout = _whole_number("GUNICORN_GRACEFUL_TIMEOUT", 30)
keepalive = 5  # Caddy reuses its connections to the web container
max_requests = _whole_number("GUNICORN_MAX_REQUESTS", 1000)
max_requests_jitter = _whole_number("GUNICORN_MAX_REQUESTS_JITTER", 100)
worker_tmp_dir = "/dev/shm" if os.path.isdir("/dev/shm") else None  # the heartbeat files live in memory: a worker does not write to the container's disk
control_socket_disable = True  # Gunicorn 26 would open a management socket under the user's home folder: not needed, and not a file a stateless container should write
accesslog = None
errorlog = "-"
capture_output = False
logconfig_dict = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "core.logging.JsonFormatter"}},
    "handlers": {"stderr": {"class": "logging.StreamHandler", "formatter": "json", "stream": "ext://sys.stderr"}},
    "root": {"level": "INFO", "handlers": ["stderr"]},  # replaces Gunicorn's own root logger, which names handlers this dict no longer has
    "loggers": {
        "gunicorn.error": {"level": "INFO", "handlers": ["stderr"], "propagate": False},
        "gunicorn.access": {"level": "INFO", "handlers": [], "propagate": False},
    },
}
