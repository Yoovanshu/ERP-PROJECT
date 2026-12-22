"""Liveness and readiness: the two small pages a load balancer, Docker and the server team ask "is this one fine?".

    /healthz   liveness. The process is up and can answer. It touches nothing else (no database, no cache), so it never fails because
               something else is down, and a slow database never makes a healthy web container look dead. Always 200 and the word "ok".
    /readyz    readiness. This container can do its job: the database answers through the application's own connection, the cache
               answers (Redis, when it is set), and no migration is waiting to be applied. 200 when all three hold, otherwise 503.
               The body is short JSON such as {"status": "ready", "checks": {"database": "ok", "cache": "ok", "migrations": "ok"}}.
               It names no host, address, version, user or error text: the reason for a failure goes to the log (logger `fcb.health`).

Both are answered by `HealthMiddleware`, the FIRST middleware, before anything else looks at the request. So neither one needs a session,
a sign-in, two-step, the privacy notice, the host check, the redirect to HTTPS or a rate limit, and neither writes a session or a cookie.
Caddy skips its access log for them (docker/Caddyfile) and Gunicorn's access log is off, so they add no noise.

Readiness is cheap but not free: it runs one query, one cache round trip and, at most once a minute, a look at the migration files. Caddy
lets only private networks reach /readyz from outside (docker/Caddyfile).
"""
import logging
import threading
import time
import uuid

from django.core.cache import cache
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.http import HttpResponse, JsonResponse

logger = logging.getLogger("fcb.health")

LIVENESS_PATH = "/healthz"
READINESS_PATH = "/readyz"
MIGRATIONS_OK_FOR = 60  # seconds a "no migration is waiting" answer is trusted; a pending migration is checked again every time

_migrations_ok_until = 0.0
_lock = threading.Lock()


def forget_migration_check():
    """Make the next readiness check read the migration files again (used by tests and after a restore)."""
    global _migrations_ok_until
    _migrations_ok_until = 0.0


def check_database():
    """"ok" when one query goes through the application's own database connection, otherwise "down" (the reason is logged)."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return "ok"
    except Exception:  # noqa: BLE001 - any failure at all means "not ready"; the reason goes to the log, never to the caller
        logger.exception("Readiness: the database did not answer")
        return "down"


def check_cache():
    """"ok" when a value written to the cache (Redis in production) is read back, otherwise "down" (the reason is logged)."""
    key = f"fcb:ready:{uuid.uuid4().hex[:12]}"
    try:
        cache.set(key, "1", 10)
        found = cache.get(key) == "1"
        cache.delete(key)
        if found:
            return "ok"
        logger.error("Readiness: the cache did not give back what was written to it")
    except Exception:  # noqa: BLE001
        logger.exception("Readiness: the cache did not answer")
    return "down"


def check_migrations():
    """"ok" when every migration is applied, "pending" when one is waiting, "down" when that could not be found out.

    A positive answer is remembered for a minute, because reading the migration files is the costly part and a migration never
    un-applies itself. A "pending" answer is never remembered, so the container turns ready the moment `migrate` finishes."""
    global _migrations_ok_until
    if time.monotonic() < _migrations_ok_until:
        return "ok"
    try:
        executor = MigrationExecutor(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            return "pending"
    except Exception:  # noqa: BLE001
        logger.exception("Readiness: the migrations could not be checked")
        return "down"
    with _lock:
        _migrations_ok_until = time.monotonic() + MIGRATIONS_OK_FOR
    return "ok"


def readiness():
    """(HTTP status, body) for /readyz. 200 and "ready" when every check says "ok", otherwise 503 and "not ready".

    The database is asked first; the migration check needs it, so it is skipped (and reported "down") when the database is."""
    checks = {"database": check_database()}
    checks["cache"] = check_cache()
    checks["migrations"] = check_migrations() if checks["database"] == "ok" else "down"
    ready = all(value == "ok" for value in checks.values())
    return (200 if ready else 503), {"status": "ready" if ready else "not ready", "checks": checks}


class HealthMiddleware:
    """Answers GET and HEAD for /healthz and /readyz and passes every other request on. It must stay the first entry in MIDDLEWARE."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in ("GET", "HEAD"):
            if request.path_info == LIVENESS_PATH:
                response = HttpResponse("ok", content_type="text/plain")
            elif request.path_info == READINESS_PATH:
                status, body = readiness()
                response = JsonResponse(body, status=status)
                response._has_been_logged = True  # Django would log every "not ready" probe as an error; the checks log their own reasons (fcb.health)
            else:
                return self.get_response(request)
            response["Cache-Control"] = "no-store"
            return response
        return self.get_response(request)
