"""Reports: the contract gathers numbers and tables from modules, a broken module never breaks the
page, access is office only, and every table downloads to Excel."""
import datetime

import pytest
from django.urls import reverse

from core.modules import FCBModule, Kpi, Report, registry
from modules.analytics import services


class _Broken(FCBModule):
    key = "zz-broken"

    def kpis(self, request):
        raise RuntimeError("boom")

    def reports(self):
        return [Report("zz-secret", "Secret", "Only for deans", ("A",), lambda request: [[1]], roles=("dean",)),
                Report("zz-open", "Open", "For every office user", ("A", "When"), lambda request: [[1, datetime.date(2026, 9, 29)], ["x", None]])]


@pytest.fixture
def broken():
    registry.register(_Broken())
    yield
    registry._modules.pop("zz-broken", None)


def _login(client, user, portal="office"):
    client.force_login(user)
    session = client.session
    session["portal"], session["two_step_ok"] = portal, True
    session.save()


def test_a_failing_module_does_not_break_the_dashboard(rf, office, broken):
    request = rf.get("/")
    request.user = office
    assert all(isinstance(k, Kpi) for k in registry.kpis_for(request))
    keys = [r.key for r in registry.reports_for(office)]
    assert "zz-open" in keys and "zz-secret" not in keys


def test_office_views_and_downloads(client, office, broken, structure):
    _login(client, office)
    assert client.get(reverse("analytics:dashboard")).status_code == 200
    page = client.get(reverse("analytics:report", args=["zz-open"])).content.decode()
    assert "29 Sep" in page
    assert client.get(reverse("analytics:report", args=["zz-open"]) + "?q=x").context["matched"] == 1
    xlsx = client.get(reverse("analytics:report", args=["zz-open"]) + "?format=xlsx")
    assert xlsx["Content-Type"].startswith("application/vnd.openxmlformats")
    assert client.get(reverse("analytics:report", args=["zz-secret"])).status_code == 404
    assert client.get(reverse("analytics:programmes")).status_code == 403  # Programmes at a glance is the Dean's (see test_report_roles.py)


def test_every_real_report_renders(client, office, structure):
    _login(client, office)
    for report in registry.reports_for(office):
        assert client.get(reverse("analytics:report", args=[report.key])).status_code == 200, report.key


def test_students_cannot_open_reports(client, student):
    _login(client, student.user, "student")
    assert client.get(reverse("analytics:dashboard")).status_code == 403


def test_display_and_attention_rules():
    assert services.display(None) == "–" and services.display(["a", "b"]) == "a; b"
    assert services.is_nonzero(3) and services.is_nonzero("12%") and not services.is_nonzero("0%") and not services.is_nonzero("–")
