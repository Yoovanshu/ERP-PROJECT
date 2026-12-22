"""/healthz (liveness) and /readyz (readiness): what they answer, what they never touch, and what makes them fail."""
import time

import pytest
from django.core.cache import cache
from django.db import OperationalError, connection
from django.db.migrations.executor import MigrationExecutor

from core import health
from core.tests.helpers import sign_in


@pytest.fixture(autouse=True)
def fresh_migration_check():
    health.forget_migration_check()
    yield
    health.forget_migration_check()


# --- liveness -----------------------------------------------------------------------------------------------------

def test_healthz_says_ok_in_plain_text_and_asks_the_database_nothing(client, db, django_assert_num_queries):
    with django_assert_num_queries(0):
        response = client.get("/healthz")
    assert response.status_code == 200 and response.content == b"ok"
    assert response["Content-Type"].startswith("text/plain") and response["Cache-Control"] == "no-store"


def test_healthz_still_answers_when_the_database_is_down(client, monkeypatch):
    def broken(*args, **kwargs):
        raise OperationalError("the database is gone")

    monkeypatch.setattr(connection, "cursor", broken)
    response = client.get("/healthz")
    assert response.status_code == 200 and response.content == b"ok"


def test_healthz_needs_no_sign_in_no_host_check_no_redirect_to_https_and_sets_no_cookie(client, db, settings):
    settings.SECURE_SSL_REDIRECT = True
    settings.ALLOWED_HOSTS = ["portal.example"]
    response = client.get("/healthz", HTTP_HOST="a-container-address:8000")  # what the probe sends: the container's own address
    assert response.status_code == 200 and not response.cookies


def test_the_health_pages_do_not_touch_the_session_of_a_signed_in_person(person, client):
    assert sign_in(client, person.email).status_code == 302
    session = client.session
    session["last_seen"] = int(time.time()) - 5 * 3600  # idle for hours: any other page would sign this person out
    session.save()
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 200
    assert client.session["last_seen"] == session["last_seen"]
    assert client.get("/portal/account/").status_code == 302  # the timeout still works for the real pages


def test_healthz_answers_head_and_leaves_other_methods_to_the_site(client, db):
    assert client.head("/healthz").status_code == 200
    assert client.post("/healthz").content != b"ok"  # a POST is the site's business (here: the usual redirect to the address with a slash)


# --- readiness ----------------------------------------------------------------------------------------------------

def test_readyz_is_ready_when_the_database_the_cache_and_the_migrations_are_fine(client, db):
    response = client.get("/readyz")
    assert response.status_code == 200 and response["Content-Type"] == "application/json"
    assert response.json() == {"status": "ready", "checks": {"database": "ok", "cache": "ok", "migrations": "ok"}}


def test_readyz_is_not_ready_when_the_database_does_not_answer_and_says_nothing_about_why(client, monkeypatch):
    def broken(*args, **kwargs):
        raise OperationalError("could not connect to server at secret-db-host.internal port 5432 password=hunter2")

    monkeypatch.setattr(connection, "cursor", broken)
    response = client.get("/readyz")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not ready" and body["checks"]["database"] == "down" and body["checks"]["migrations"] == "down"
    assert "secret-db-host" not in response.content.decode() and "hunter2" not in response.content.decode()


def test_readyz_is_not_ready_when_the_cache_does_not_answer_and_names_no_address(client, db, monkeypatch):
    def broken(*args, **kwargs):
        raise ConnectionError("Error connecting to redis://:secret@redis.internal:6379")

    monkeypatch.setattr(cache, "set", broken)
    response = client.get("/readyz")
    assert response.status_code == 503 and response.json()["checks"] == {"database": "ok", "cache": "down", "migrations": "ok"}
    assert "redis.internal" not in response.content.decode()


def test_readyz_is_not_ready_when_a_migration_is_waiting_and_ready_again_once_it_is_applied(client, db, monkeypatch):
    plan = [("core", "0099_new")]
    monkeypatch.setattr(MigrationExecutor, "migration_plan", lambda self, targets, clean_start=False: list(plan))
    response = client.get("/readyz")
    assert response.status_code == 503 and response.json()["checks"]["migrations"] == "pending"
    assert client.get("/readyz").status_code == 503  # a pending answer is never remembered
    plan.clear()  # `migrate` finished
    assert client.get("/readyz").status_code == 200


def test_a_ready_answer_for_the_migrations_is_trusted_for_a_minute_so_the_files_are_not_read_on_every_probe(db, monkeypatch):
    assert health.check_migrations() == "ok"

    def explode(*args, **kwargs):
        raise AssertionError("the migration files were read again")

    monkeypatch.setattr(MigrationExecutor, "migration_plan", explode)
    assert health.check_migrations() == "ok"
    health.forget_migration_check()
    assert health.check_migrations() == "down"  # asked again, and the broken executor is reported as "down", not as an error page


def test_readyz_never_reveals_hosts_versions_users_or_settings(client, db, settings):
    text = client.get("/readyz").content.decode()
    for secret in (settings.SECRET_KEY, str(settings.DATABASES["default"]["NAME"]), "django", "postgres", "sqlite", "redis://"):
        assert secret not in text.lower()


def test_a_failed_check_is_written_to_the_log_for_the_server_team(client, db, monkeypatch, caplog):
    monkeypatch.setattr(cache, "set", lambda *a, **k: (_ for _ in ()).throw(ConnectionError("no route to redis")))
    client.get("/readyz")
    assert any(record.name == "fcb.health" and "cache did not answer" in record.getMessage() for record in caplog.records)


# --- where the stack uses them ---------------------------------------------------------------------------------------

def test_the_health_middleware_is_the_first_one_so_nothing_else_runs_before_it(settings):
    assert settings.MIDDLEWARE[0] == "core.health.HealthMiddleware"
    assert settings.MIDDLEWARE[1] == "core.middleware.RequestIdMiddleware"
