"""seed_demo on PostgreSQL: a real server's database is never given demo accounts, whatever flag was typed.

The decision is a plain function (refusal), so it is tested with the word "postgresql" and no server. The command itself is tested on SQLite."""
from io import StringIO

import pytest
from django.db import connection
from django.core.management import call_command
from django.core.management.base import CommandError

from core.management.commands.seed_demo import refusal


def test_a_postgresql_database_is_refused_when_demo_mode_is_off_even_with_force():
    problem = refusal(demo_mode=False, force=True, vendor="postgresql", demo_database=False, real_accounts=False)
    assert "PostgreSQL" in problem and "--demo-database" in problem


def test_demo_mode_off_and_no_force_is_refused_everywhere_as_before():
    for vendor in ("sqlite", "postgresql"):
        assert "DEMO_MODE is off" in refusal(demo_mode=False, force=False, vendor=vendor, demo_database=True, real_accounts=False)


def test_a_postgresql_demo_database_is_allowed_with_the_explicit_flag_when_it_holds_no_real_account():
    assert refusal(demo_mode=False, force=True, vendor="postgresql", demo_database=True, real_accounts=False) == ""


def test_the_flag_does_not_help_when_the_postgresql_database_already_holds_a_real_account():
    problem = refusal(demo_mode=False, force=True, vendor="postgresql", demo_database=True, real_accounts=True)
    assert "not demo accounts" in problem


def test_the_demo_and_load_test_setting_is_enough_on_postgresql_because_production_only_allows_it_on_purpose():
    """DEMO_MODE is on in the laptop stack (compose.yaml) and the load-test stack (scripts/load/compose.load.yaml, with ALLOW_DEMO_MODE_IN_PRODUCTION).
    Production settings refuse to start with it on otherwise, so a real server never gets here."""
    assert refusal(demo_mode=True, force=False, vendor="postgresql", demo_database=False, real_accounts=False) == ""
    assert refusal(demo_mode=True, force=False, vendor="postgresql", demo_database=False, real_accounts=True) == ""


def test_sqlite_behaves_as_it_always_did_the_laptop_database():
    assert refusal(demo_mode=True, force=False, vendor="sqlite", demo_database=False, real_accounts=True) == ""
    assert refusal(demo_mode=False, force=True, vendor="sqlite", demo_database=False, real_accounts=True) == ""


@pytest.mark.skipif(connection.vendor != "sqlite", reason="the SQLite case; on PostgreSQL the guard refuses a database that is not marked as a demo one (tested above)")
def test_the_command_refuses_with_demo_mode_off_and_still_runs_with_force_on_sqlite(db, roles, settings):
    settings.FCB = {**settings.FCB, "DEMO_MODE": False}
    with pytest.raises(CommandError, match="DEMO_MODE is off"):
        call_command("seed_demo", "--only", "core", stdout=StringIO())
    call_command("seed_demo", "--only", "core", "--force", stdout=StringIO())  # SQLite is the laptop's database: unchanged
