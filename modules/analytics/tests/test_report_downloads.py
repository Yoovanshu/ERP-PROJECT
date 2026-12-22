"""Who may download a report as Excel: a table that names people only for office staff, a table of figures for the Dean as well."""
import pytest
from django.urls import reverse

from core.models import AuditEvent
from core.modules import registry

NAMED = ["fee-status", "open-requests", "documents-issued", "phd-scholars", "hall-bookings", "attendance-shortages"]
FIGURES = ["placements", "hall-use", "profile-completion", "grievances"]


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dara")


def xlsx(key):
    return reverse("analytics:report", args=[key]) + "?format=xlsx"


@pytest.mark.parametrize("key", NAMED)
def test_the_dean_reads_a_table_that_names_people_but_cannot_download_it(client, dean, structure, key):
    client.force_login(dean)
    page = client.get(reverse("analytics:report", args=[key]))
    assert page.status_code == 200 and page.context["can_download"] is False
    assert "Download Excel" not in page.content.decode()
    before = AuditEvent.objects.filter(action="export").count()
    assert client.get(xlsx(key)).status_code == 403
    assert AuditEvent.objects.filter(action="export").count() == before  # nothing was exported


@pytest.mark.parametrize("key", NAMED)
def test_office_staff_download_a_table_that_names_people_and_it_is_logged(client, office, structure, key):
    client.force_login(office)
    response = client.get(xlsx(key))
    assert response.status_code == 200 and response["Content-Type"].startswith("application/vnd.openxmlformats")
    assert AuditEvent.objects.filter(action="export", summary__startswith="Report downloaded").exists()


@pytest.mark.parametrize("key", FIGURES)
def test_the_dean_downloads_a_table_of_figures(client, dean, structure, key):
    client.force_login(dean)
    assert client.get(reverse("analytics:report", args=[key])).context["can_download"] is True
    assert client.get(xlsx(key)).status_code == 200


def test_the_dean_still_downloads_programmes_at_a_glance(client, dean, structure):
    client.force_login(dean)
    assert client.get(reverse("analytics:programmes") + "?format=xlsx").status_code == 200


def test_the_dashboard_offers_the_dean_no_excel_button_for_a_named_table(client, dean, office, structure):
    client.force_login(dean)
    page = client.get(reverse("analytics:dashboard")).content.decode()
    assert xlsx("fee-status") not in page and xlsx("placements") in page and reverse("analytics:report", args=["fee-status"]) in page
    client.force_login(office)
    assert xlsx("fee-status") in client.get(reverse("analytics:dashboard")).content.decode()


def test_a_report_that_does_not_say_otherwise_counts_as_naming_people():
    from core.modules import Report

    assert Report("x", "X", "A table", ("A",), lambda request: []).named is True  # the safe default: a new table is office staff only


def test_every_real_report_is_classified_here_so_a_new_one_is_decided_on_purpose():
    everyone = type("Everyone", (), {"has_role": lambda self, *roles: True})()
    assert {r.key for r in registry.reports_for(everyone)} <= set(NAMED) | set(FIGURES)
    assert {r.key for r in registry.reports_for(everyone) if not r.named} == set(FIGURES) & {r.key for r in registry.reports_for(everyone)}
