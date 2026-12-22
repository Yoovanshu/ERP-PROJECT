"""Grievance access codes are stored as salted hashes. The plain code is shown once, at submission."""
import importlib

import pytest
from django.apps import apps
from django.db import connection
from django.urls import reverse

from modules.grievance import services
from modules.grievance.models import Grievance

TEXT = "Something happened that the committee should know about, and it needs a careful reading."


def raw_code(item):
    with connection.cursor() as cursor:
        cursor.execute("SELECT access_code FROM grievance_grievance WHERE id = %s", [item.pk.hex if connection.vendor == "sqlite" else str(item.pk)])
        return cursor.fetchone()[0]


def test_the_database_holds_a_hash_never_the_code(db):
    item = services.submit("other", "Water cooler", TEXT, name="Rekha", email="rekha@example.com")
    plain = item.plain_access_code
    assert len(plain) == 10 and plain != item.access_code
    stored = raw_code(item)
    assert stored.startswith("pbkdf2_sha256$") or stored.startswith("md5$") or "$" in stored  # the test settings use a fast hasher; production uses PBKDF2
    assert plain not in stored and plain.lower() not in stored
    assert not hasattr(Grievance.objects.get(pk=item.pk), "plain_access_code")  # nothing but the hash is kept


def test_the_tracking_page_compares_against_the_hash_and_forgives_capitals_spaces_and_dashes(db):
    item = services.submit("other", "Water cooler", TEXT, name="Rekha")
    plain = item.plain_access_code
    for typed in (plain, plain.lower(), f" {plain[:5]}-{plain[5:]} ".lower(), plain[:5] + " " + plain[5:]):
        assert services.find(item.ticket_no.lower(), typed) == item, typed
    assert services.find(item.ticket_no, plain[:-1] + ("A" if plain[-1] != "A" else "B")) is None
    assert services.find(item.ticket_no, "") is None and services.find("", plain) is None and services.find("GR-2099-9999", plain) is None


def test_a_code_does_not_open_another_ticket(db):
    first = services.submit("other", "One", TEXT, name="A")
    second = services.submit("other", "Two", TEXT, name="B")
    assert services.find(second.ticket_no, first.plain_access_code) is None and services.find(first.ticket_no, first.plain_access_code) == first


def test_an_empty_or_unhashed_stored_value_never_matches(db):
    assert services.code_matches("ABC123", "") is False and services.code_matches("ABC123", "ABC123") is False
    anonymised = Grievance.objects.create(ticket_no="GR-2026-0900", access_code="", category="other", subject="S", description=TEXT)
    assert services.find(anonymised.ticket_no, "ABC123") is None


def test_the_receipt_shows_the_code_once(client, db):
    response = client.post(reverse("grievance:public"), {"category": "infrastructure", "subject": "Water cooler", "description": TEXT, "name": "Rekha", "email": "r@example.com"})
    assert response.status_code == 302
    item = Grievance.objects.get()
    first = client.get(reverse("grievance:received")).content.decode()
    # the code itself is not in the database, so the page can only show it from the session, once
    assert item.ticket_no in first and "Access code" in first and "write it down now" in first
    code = first.split('class="stub__code">')[1].split("<")[0]
    assert services.find(item.ticket_no, code) == item
    second = client.get(reverse("grievance:received")).content.decode()
    assert item.ticket_no in second and code not in second and "Shown once" in second
    assert client.session["grievance_receipt"]["code"] == ""


def test_the_code_is_not_in_the_audit_log_or_the_emails(db, client):
    from django.core import mail

    from core.models import AuditEvent

    item = services.submit("other", "Water cooler", TEXT, name="Rekha", email="r@example.com")
    assert not any(item.plain_access_code in f"{e.summary} {e.changes}" for e in AuditEvent.objects.all())
    assert not any(item.plain_access_code in m.body for m in mail.outbox)


def test_the_migration_hashes_the_codes_already_in_the_table_and_is_safe_to_run_twice(db):
    migration = importlib.import_module("modules.grievance.migrations.0004_hash_access_codes")
    old = Grievance.objects.create(ticket_no="GR-2025-0001", access_code="a1b2c3", category="other", subject="Old", description=TEXT)
    blank = Grievance.objects.create(ticket_no="GR-2025-0002", access_code="", category="other", subject="Gone", description=TEXT)
    migration.hash_existing(apps, None)
    old.refresh_from_db()
    assert "$" in old.access_code and "a1b2c3" not in old.access_code.lower()
    assert services.find("GR-2025-0001", "A1B2C3") == old and services.find("gr-2025-0001", "a1b2c3") == old  # the old six-character code still works
    again = old.access_code
    migration.hash_existing(apps, None)
    old.refresh_from_db()
    blank.refresh_from_db()
    assert old.access_code == again and blank.access_code == ""
