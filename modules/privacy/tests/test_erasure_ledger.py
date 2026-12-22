"""Erasures through the rights request page write the ledger (core/erasure_ledger.py), and an unwritable ledger stops them with a readable reason."""
import json

import pytest

from modules.privacy import rights, services
from modules.privacy.models import RightsRequest
from modules.privacy.tests.test_rights import ask


@pytest.fixture
def ledger(settings, tmp_path):
    path = tmp_path / "ledger" / "erasures.jsonl"
    settings.ERASURE_LEDGER_PATH = str(path)
    return path


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_an_erasure_through_the_rights_request_page_records_rights_request(ledger, student, officer, dean, notice, django_capture_on_commit_callbacks):
    row = ask(student.user, "erasure", "Please erase my data")
    with django_capture_on_commit_callbacks(execute=True):
        rights.approve_erasure(row, officer, "Your data was anonymised.")
    assert [(entry["user_id"], entry["reason"]) for entry in lines(ledger)] == [(student.user.pk, "rights_request")]
    assert RightsRequest.objects.get(pk=row.pk).status == "completed"


def test_the_rights_request_page_shows_the_reason_when_the_ledger_cannot_be_written(settings, tmp_path, student, officer, dean, notice):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x", encoding="utf-8")
    settings.ERASURE_LEDGER_PATH = str(blocker / "erasures.jsonl")
    row = ask(student.user, "erasure", "Please erase my data")
    with pytest.raises(services.PrivacyProblem, match="ledger cannot be written"):
        rights.approve_erasure(row, officer, "Done")
    row.refresh_from_db()
    assert row.status != "completed"
