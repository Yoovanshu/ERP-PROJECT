"""Settings for scale: the database behind a transaction pooler, Redis for the cache, sessions that survive a lost cache key.

Settings are read in a fresh interpreter, because a settings module is read once per process and the tests run with the test settings.
"""
import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from django.conf import settings
from django.core.cache import cache
from django.db.models import F

from core.models import User
from core.tests.helpers import PRODUCTION_ENV, sign_in

ROOT = Path(settings.BASE_DIR)


def read_settings(module, expression, **env):
    """Evaluate a Python `expression` over `settings` in a new process that uses settings `module` and the extra environment `env`."""
    program = f"import json; from django.conf import settings; print(json.dumps({expression}, default=str))"
    base = {key: value for key, value in os.environ.items() if key not in ("DATABASE_URL", "REDIS_URL", "SECRET_KEY", "FCB_ASYNC_TASKS")}
    result = subprocess.run([sys.executable, "-c", program], cwd=ROOT, capture_output=True, text=True,
                            env={**base, "DJANGO_SETTINGS_MODULE": module, "PYTHONPATH": str(ROOT), **env})
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# --- the database behind PgBouncer -----------------------------------------------------------------------------

def test_a_postgresql_address_gets_the_settings_a_transaction_pooler_needs():
    db = read_settings("config.settings.dev", "settings.DATABASES['default']", DATABASE_URL="postgres://fcb:secret@pgbouncer:6432/fcb")
    assert db["HOST"] == "pgbouncer" and db["PORT"] == 6432
    assert db["DISABLE_SERVER_SIDE_CURSORS"] is True  # a server-side cursor is session state, which a pooler does not keep
    assert db["CONN_HEALTH_CHECKS"] is True  # a kept connection is checked before it is reused, so a restarted pooler shows nobody an error
    assert db["CONN_MAX_AGE"] == 60


def test_the_connection_age_can_be_changed_and_zero_means_a_new_connection_every_request():
    db = read_settings("config.settings.dev", "settings.DATABASES['default']", DATABASE_URL="postgres://fcb:s@db:5432/fcb", CONN_MAX_AGE="0")
    assert db["CONN_MAX_AGE"] == 0


def test_the_direct_database_address_is_empty_unless_it_is_set():
    assert read_settings("config.settings.dev", "settings.DIRECT_DATABASE_URL") == ""
    assert read_settings("config.settings.dev", "settings.DIRECT_DATABASE_URL", DIRECT_DATABASE_URL="postgres://fcb:s@db:5432/fcb") == "postgres://fcb:s@db:5432/fcb"


def test_no_code_keeps_state_in_a_database_session_which_a_pooler_would_lose():
    """Session-level PostgreSQL features break under transaction pooling. A new use of one fails this test, with a pointer to why."""
    forbidden = ("pg_advisory_lock(", "pg_try_advisory_lock(", "LISTEN ", "NOTIFY ", "PREPARE ", "DECLARE ", "CREATE TEMP", "SET SESSION", "set_config(")
    found = []
    for folder in ("core", "modules", "portals", "ui", "config"):
        for path in (ROOT / folder).rglob("*.py"):
            if "tests" in path.parts or "migrations" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            found += [f"{path.relative_to(ROOT)}: {word.strip()}" for word in forbidden if word in text]
    assert not found, "These keep state in a PostgreSQL session, which PgBouncer's transaction pooling does not allow: " + "; ".join(found)


def test_the_audit_chain_uses_a_lock_that_ends_with_its_transaction():
    text = (ROOT / "core" / "audit.py").read_text(encoding="utf-8")
    assert "pg_advisory_xact_lock" in text and "pg_advisory_lock(" not in text


# --- Redis and sessions -----------------------------------------------------------------------------------------

def test_the_cache_keeps_its_prefix_and_bounds_every_wait_on_redis():
    caches = read_settings("config.settings.dev", "settings.CACHES", REDIS_URL="redis://redis:6379/0")
    default = caches["default"]
    assert default["BACKEND"].endswith("RedisCache") and default["KEY_PREFIX"] == "fcb" and default["TIMEOUT"] == 300
    assert default["OPTIONS"]["socket_timeout"] == 2 and default["OPTIONS"]["socket_connect_timeout"] == 2


def test_production_keeps_sessions_in_the_database_and_in_the_cache():
    prod = {"SECRET_KEY": "a-production-key-for-this-test-only-and-long-enough", "DATABASE_URL": "sqlite:///db.sqlite3", **PRODUCTION_ENV}
    assert read_settings("config.settings.prod", "settings.SESSION_ENGINE", **prod) == "django.contrib.sessions.backends.cached_db"
    assert read_settings("config.settings.dev", "settings.SESSION_ENGINE") == "django.contrib.sessions.backends.db"


def test_background_work_is_on_in_production_and_off_everywhere_else(tmp_path):
    prod = {"SECRET_KEY": "a-production-key-for-this-test-only-and-long-enough", "DATABASE_URL": "sqlite:///db.sqlite3", **PRODUCTION_ENV}
    assert read_settings("config.settings.prod", "settings.FCB_ASYNC_TASKS", **prod) is True
    assert read_settings("config.settings.prod", "settings.FCB_ASYNC_TASKS", FCB_ASYNC_TASKS="0", **prod) is False
    assert read_settings("config.settings.dev", "settings.FCB_ASYNC_TASKS") is False
    assert read_settings("config.settings.standalone", "settings.FCB_ASYNC_TASKS", FCB_DATA_DIR=str(tmp_path)) is False  # the Windows app has no worker
    assert settings.FCB_ASYNC_TASKS is False  # the tests


@pytest.fixture
def cached_db_sessions(settings):
    settings.SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"


def test_a_person_stays_signed_in_when_redis_loses_the_session_copy(person, client, cached_db_sessions):
    assert sign_in(client, person.email).status_code == 302
    assert client.get("/portal/account/").status_code == 200
    cache.clear()  # a Redis restart, or the key dropped to make room
    assert client.get("/portal/account/").status_code == 200


def test_ending_a_persons_sessions_still_works_with_the_cache_copy(person, client, cached_db_sessions):
    assert sign_in(client, person.email).status_code == 302
    assert client.get("/portal/account/").status_code == 200  # the cache now holds the session
    User.objects.filter(pk=person.pk).update(session_version=F("session_version") + 1)
    assert client.get("/portal/account/").status_code == 302


# --- every key the application writes has a timeout ----------------------------------------------------------------

def cache_writes():
    """Every call of cache.set / add / get_or_set / set_many / touch in the project's own code: (file, line, call node)."""
    for folder in ("core", "modules", "portals", "ui", "config"):
        for path in (ROOT / folder).rglob("*.py"):
            if "tests" in path.parts:
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) \
                        and node.func.value.id == "cache" and node.func.attr in ("set", "add", "get_or_set", "set_many", "touch"):
                    yield path.relative_to(ROOT), node.lineno, node


def test_every_cache_write_gives_a_timeout_so_redis_never_holds_a_key_for_ever():
    missing = []
    for path, line, node in cache_writes():
        positions = {"set": 2, "add": 2, "get_or_set": 2, "set_many": 1, "touch": 1}[node.func.attr]
        keyword = next((k for k in node.keywords if k.arg == "timeout"), None)
        given = keyword is not None or len(node.args) > positions
        value = keyword.value if keyword is not None else (node.args[positions] if len(node.args) > positions else None)
        if not given or (isinstance(value, ast.Constant) and value.value is None):
            missing.append(f"{path}:{line}")
    assert not missing, "A cache key without a timeout lives until Redis evicts it. Give these a timeout: " + ", ".join(missing)


def test_the_check_has_teeth_it_sees_the_cache_writes_of_the_project():
    seen = {str(path) for path, _, _ in cache_writes()}
    assert any(name.endswith("ratelimit.py") for name in seen) and len(seen) >= 4


# --- the stack file ------------------------------------------------------------------------------------------------

def compose():
    return yaml.safe_load((ROOT / "compose.prod.yaml").read_text(encoding="utf-8"))


def test_pgbouncer_is_a_pinned_unpublished_service_that_pools_by_transaction_and_has_a_health_check():
    service = compose()["services"]["pgbouncer"]
    image = service["image"]
    assert ":" in image and not image.endswith(":latest") and image.split(":")[1][0] in "v0123456789"
    assert "ports" not in service  # only the other containers reach it
    assert service["environment"]["POOL_MODE"] == "transaction"
    assert "MAX_CLIENT_CONN" in service["environment"] and "DEFAULT_POOL_SIZE" in service["environment"]
    assert service["healthcheck"]["test"] and service["logging"]["driver"] == "${LOG_DRIVER:-journald}"


def test_the_application_connects_through_pgbouncer_and_only_migrate_goes_straight_to_the_database():
    services = compose()["services"]
    for name in ("web", "jobs"):
        assert "@pgbouncer:6432/" in services[name]["environment"]["DATABASE_URL"], name
        assert "pgbouncer" in services[name]["depends_on"], name
    direct = services["web"]["environment"]["DIRECT_DATABASE_URL"]
    assert "@db:5432/" in direct
    assert "DIRECT_DATABASE_URL" in (ROOT / "docker" / "entrypoint.sh").read_text(encoding="utf-8")


def test_redis_drops_the_least_recently_used_keys_and_its_size_comes_from_the_environment():
    command = compose()["services"]["redis"]["command"]
    assert "--maxmemory-policy allkeys-lru" in command and "${REDIS_MAXMEMORY:-512mb}" in command


# --- production refuses the placeholders of .env.example ------------------------------------------------------------

def _start(**env):
    """Run the production settings with `env` in a new process; returns (exit code, error text)."""
    base = {key: value for key, value in os.environ.items() if key not in ("DATABASE_URL", "REDIS_URL", "SECRET_KEY", "FCB_ASYNC_TASKS", "DEMO_MODE",
                                                                        "POSTGRES_PASSWORD", "ALLOW_DEMO_MODE_IN_PRODUCTION")}
    result = subprocess.run([sys.executable, "-c", "import django; django.setup()"], cwd=ROOT, capture_output=True, text=True, timeout=60,
                            env={**base, "DJANGO_SETTINGS_MODULE": "config.settings.prod", "DATABASE_URL": "sqlite:///db.sqlite3", **PRODUCTION_ENV, **env})
    return result.returncode, result.stderr


@pytest.mark.parametrize("key", ["change-me-to-a-long-random-string", "dev-only-insecure-key", "short-but-not-a-placeholder"])
def test_production_refuses_a_placeholder_or_short_secret_key(key):
    code, error = _start(SECRET_KEY=key)
    assert code != 0 and "Set a real SECRET_KEY" in error


def test_production_refuses_the_placeholder_database_password():
    code, error = _start(SECRET_KEY="k" * 50, POSTGRES_PASSWORD="change-me-too")
    assert code != 0 and "POSTGRES_PASSWORD is still the placeholder" in error


def test_production_refuses_demo_mode_unless_a_test_stack_allows_it_on_purpose():
    code, error = _start(SECRET_KEY="k" * 50, DEMO_MODE="true")
    assert code != 0 and "DEMO_MODE is on" in error
    code, error = _start(SECRET_KEY="k" * 50, DEMO_MODE="true", ALLOW_DEMO_MODE_IN_PRODUCTION="true")
    assert code == 0, error


def test_production_starts_with_real_values():
    code, error = _start(SECRET_KEY="k" * 50, POSTGRES_PASSWORD="a-real-password")
    assert code == 0, error


def test_the_deploy_check_warns_when_staff_need_no_two_step_code(settings):
    from django.core import checks

    settings.DEBUG = False
    settings.FCB = {**settings.FCB, "REQUIRE_TWO_STEP_FOR_STAFF": False}
    assert "fcb.W003" in {message.id for message in checks.run_checks(include_deployment_checks=True)}
    settings.FCB = {**settings.FCB, "REQUIRE_TWO_STEP_FOR_STAFF": True}
    assert "fcb.W003" not in {message.id for message in checks.run_checks(include_deployment_checks=True)}
