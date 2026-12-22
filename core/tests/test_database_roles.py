"""The limited database logins: fcb_owner for `migrate`, fcb_app for the running site, set up by docker/db-init/10-app-roles.sh.

The files are read and held to what the design promises, and the migration step is run against a stand-in schema editor. Nothing here needs Docker. The one PostgreSQL-only test runs where the suite runs against PostgreSQL (DATABASE_URL set)."""
import importlib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from django.conf import settings
from django.db import connection

from core.tests.helpers import PRODUCTION_ENV

ROOT = Path(settings.BASE_DIR)
SCRIPT = ROOT / "docker" / "db-init" / "10-app-roles.sh"
MIGRATION = "core.migrations.0014_app_login_audit_privileges"


def compose():
    return yaml.safe_load((ROOT / "compose.prod.yaml").read_text(encoding="utf-8"))


def environment(name):
    return compose()["services"][name]["environment"]


# --- the script --------------------------------------------------------------------------------------------------------

def test_the_script_makes_two_logins_that_are_not_superusers_and_keeps_the_site_login_to_rows_only():
    text = SCRIPT.read_text(encoding="utf-8")
    assert os.access(SCRIPT, os.X_OK) or sys.platform == "win32"
    for login in ("fcb_owner", "fcb_app"):
        assert re.search(rf"ALTER ROLE {login} LOGIN PASSWORD :'\w+' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION", text)
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO fcb_app" in text
    assert "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO fcb_app" in text
    assert re.search(r"ALTER DEFAULT PRIVILEGES FOR ROLE fcb_owner IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO fcb_app", text)
    assert "REVOKE UPDATE, DELETE, TRUNCATE ON public.core_auditevent FROM fcb_app" in text
    assert "REVOKE ALL ON DATABASE" in text and "FROM PUBLIC" in text  # nobody else may connect
    for forbidden in ("SUPERUSER;", "WITH SUPERUSER", " CREATEDB ", "GRANT ALL", "DROP ", "TRUNCATE ON ALL", "REASSIGN OWNED"):
        assert forbidden not in text.replace("NOSUPERUSER", ""), forbidden


def test_the_script_does_nothing_unless_both_passwords_are_set_and_refuses_the_placeholders():
    text = SCRIPT.read_text(encoding="utf-8")
    assert re.search(r'if \[ -z "\$\{FCB_OWNER_PASSWORD:-\}" \] \|\| \[ -z "\$\{FCB_APP_PASSWORD:-\}" \]; then', text)
    assert "exit 0" in text.split("DB=")[0] and "*change-me*" in text
    result = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, timeout=30,
                            env={"PATH": os.environ["PATH"], "POSTGRES_USER": "fcb"})  # no passwords at all: nothing is run, so no database is needed
    assert result.returncode == 0 and "no limited logins are made" in result.stdout
    placeholder = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, timeout=30,
                                 env={"PATH": os.environ["PATH"], "FCB_OWNER_PASSWORD": "change-me-owner", "FCB_APP_PASSWORD": "a-real-one"})
    assert placeholder.returncode == 1 and "placeholder" in placeholder.stdout


def test_the_script_never_puts_a_password_on_a_command_line():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "\\getenv owner_pw FCB_OWNER_PASSWORD" in text and "\\getenv app_pw FCB_APP_PASSWORD" in text  # read inside psql from the environment
    assert not re.search(r"psql[^\n]*(-v \w*pw|PASSWORD=)", text)


# --- the compose file --------------------------------------------------------------------------------------------------

def test_the_site_logs_in_as_the_app_login_and_migrate_as_the_owner_and_both_default_to_what_every_server_used_before():
    shared = compose()["x-app-environment"]
    assert shared["DATABASE_URL"] == "postgres://${DB_APP_USER:-fcb}:${DB_APP_PASSWORD:-${POSTGRES_PASSWORD:?Set POSTGRES_PASSWORD in .env}}@pgbouncer:6432/fcb"
    assert shared["DIRECT_DATABASE_URL"] == "postgres://${DB_OWNER_USER:-fcb}:${DB_OWNER_PASSWORD:-${POSTGRES_PASSWORD:?Set POSTGRES_PASSWORD in .env}}@db:5432/fcb"
    assert environment("migrate")["DATABASE_URL"] == shared["DIRECT_DATABASE_URL"]  # migrate: straight to PostgreSQL, as the owner
    assert environment("pgbouncer")["DATABASE_URL"].startswith("postgres://${DB_APP_USER:-fcb}:${DB_APP_PASSWORD:-")
    assert "${DB_APP_USER:-fcb}" in " ".join(compose()["services"]["pgbouncer"]["healthcheck"]["test"])


def test_an_env_file_with_none_of_the_new_variables_changes_nothing_for_an_existing_server():
    """Every new variable has the old value as its default: the user fcb with POSTGRES_PASSWORD, and no limited login is made."""
    text = (ROOT / "compose.prod.yaml").read_text(encoding="utf-8")
    for name, old in (("DB_APP_USER", "fcb"), ("DB_OWNER_USER", "fcb")):
        assert f"${{{name}:-{old}}}" in text
    for name in ("DB_APP_PASSWORD", "DB_OWNER_PASSWORD"):
        assert f"${{{name}:-${{POSTGRES_PASSWORD" in text
    assert environment("db")["FCB_OWNER_PASSWORD"] == "${DB_OWNER_PASSWORD:-}" and environment("db")["FCB_APP_PASSWORD"] == "${DB_APP_PASSWORD:-}"


def test_the_database_container_runs_the_script_on_first_start_from_a_read_only_mount():
    db = compose()["services"]["db"]
    assert "./docker/db-init:/docker-entrypoint-initdb.d:ro" in db["volumes"]
    assert db["environment"]["POSTGRES_USER"] == "fcb"  # the administrator login stays: the backup and the restore use it


def test_the_load_test_stack_lets_the_right_login_read_the_pgbouncer_console():
    assert "ADMIN_USERS: ${DB_APP_USER:-fcb}" in (ROOT / "scripts" / "load" / "compose.load.yaml").read_text(encoding="utf-8")


def test_the_environment_example_makes_the_limited_logins_the_default_for_a_new_server_with_placeholder_passwords_that_production_refuses():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^DB_APP_USER=fcb_app$", text, flags=re.M) and re.search(r"^DB_OWNER_USER=fcb_owner$", text, flags=re.M)
    assert re.search(r"^DB_APP_PASSWORD=change-me-app$", text, flags=re.M) and re.search(r"^DB_OWNER_PASSWORD=change-me-owner$", text, flags=re.M)


@pytest.mark.parametrize("name", ["DB_APP_PASSWORD", "DB_OWNER_PASSWORD", "REDIS_PASSWORD"])
def test_production_refuses_a_placeholder_for_each_new_password(name):
    keep = {key: value for key, value in os.environ.items() if key not in ("DATABASE_URL", "SECRET_KEY", "FIELD_ENCRYPTION_KEY", "DEMO_MODE", "POSTGRES_PASSWORD")}
    result = subprocess.run([sys.executable, "-c", "import django; django.setup()"], cwd=ROOT, capture_output=True, text=True, timeout=60,
                            env={**keep, "DJANGO_SETTINGS_MODULE": "config.settings.prod", "SECRET_KEY": "k" * 50, "DATABASE_URL": "sqlite:///db.sqlite3",
                                 **PRODUCTION_ENV, name: "change-me-please"})
    assert result.returncode != 0 and f"{name} is still the placeholder" in result.stderr


# --- the migration -----------------------------------------------------------------------------------------------------

class FakeEditor:
    def __init__(self, vendor):
        self.connection = type("Connection", (), {"vendor": vendor})()
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append(sql)


def test_the_migration_takes_update_delete_and_truncate_on_the_audit_log_from_the_app_login_on_postgresql_only():
    module = importlib.import_module(MIGRATION)
    postgres, sqlite = FakeEditor("postgresql"), FakeEditor("sqlite")
    module.restrict_the_audit_log_for_the_site_login(None, postgres)
    module.restrict_the_audit_log_for_the_site_login(None, sqlite)
    assert len(postgres.executed) == 1 and "REVOKE UPDATE, DELETE, TRUNCATE ON core_auditevent FROM fcb_app" in postgres.executed[0]
    assert "rolname = 'fcb_app'" in postgres.executed[0]  # only when the login exists: a laptop or a server that has not switched does nothing
    assert sqlite.executed == []


@pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL (run with DATABASE_URL set)")
def test_the_migration_statement_runs_on_postgresql_whether_or_not_the_login_exists(db):
    module = importlib.import_module(MIGRATION)
    with connection.schema_editor() as editor:
        module.restrict_the_audit_log_for_the_site_login(None, editor)
