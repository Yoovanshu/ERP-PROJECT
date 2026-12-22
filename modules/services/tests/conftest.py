"""Fixtures for the Service Desk tests that use the real PDF engine and the office screens."""
import os

import pytest

from core.pdf import PdfEngineMissing, render_pdf
from modules.services import services
from modules.services.models import ServiceType
from modules.services.seed import seed_reference

from .samples import PROFILE


@pytest.fixture
def desk(db, roles, structure, monkeypatch):
    """Service types from the reference seed and a verified profile. The PDF engine is NOT faked here."""
    seed_reference()
    monkeypatch.setattr(services, "profile_values", lambda student: dict(PROFILE))
    monkeypatch.setattr(services, "missing_for", lambda student, stype: [])
    return {t.key: t for t in ServiceType.objects.all()}


@pytest.fixture
def pdf_engine():
    try:
        render_pdf("<p>x</p>")
    except PdfEngineMissing:
        if os.environ.get("FCB_REQUIRE_PDF"):  # the GitHub checks promise PDFs on Linux and Windows: a missing engine there is a failure
            raise
        pytest.skip("The PDF engine (WeasyPrint with Pango) is not installed on this computer.")


@pytest.fixture
def request_for(desk, student):
    student.du_enrolment_no, student.exam_roll_no = "DU2026MBA017", "R-17"
    student.save()
    return services.submit_request(student, desk["bonafide"], "Passport application", {"note": "Please hurry"}, student.user)


@pytest.fixture
def office_client(client, office):
    client.force_login(office)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    return client
