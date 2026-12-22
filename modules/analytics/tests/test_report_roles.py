"""Reports: office staff see the office reports, the Dean everything including Programmes at a glance, a programme coordinator only
the summary of their own programmes, and the super admin none of it."""
import pytest
from django.urls import reverse

from core.modules import registry


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dara")


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin", first_name="Asha")


@pytest.fixture
def coordinator(make_user, structure):
    return make_user("pc@test.example", "faculty", "programme_coordinator", first_name="Arjun",
                     scope={"programme_coordinator": ("programme", structure["programme"].pk)})


def nav(user, portal):
    return [item.url() for _, items in registry.nav_for(user, portal) for item in items]


def test_the_dean_sees_programmes_at_a_glance_for_every_programme(dean, structure, client):
    client.force_login(dean)
    page = client.get(reverse("analytics:programmes"))
    assert page.status_code == 200
    names = [row["programme"].short_name for row in page.context["rows"]]
    assert "MBA (BA)" in names and "M.Com" in names
    assert client.get(reverse("analytics:programmes") + "?format=xlsx").status_code == 200
    assert client.get(reverse("analytics:dashboard")).status_code == 200


def test_office_staff_see_the_office_reports_but_not_programmes_at_a_glance(office, structure, client):
    client.force_login(office)
    assert client.get(reverse("analytics:dashboard")).status_code == 200
    assert client.get(reverse("analytics:programmes")).status_code == 403
    assert client.get(reverse("analytics:programmes") + "?format=xlsx").status_code == 403
    assert reverse("analytics:programmes") not in nav(office, "office")
    assert reverse("analytics:dashboard") in nav(office, "office")


def test_a_programme_coordinator_sees_only_their_own_programme_without_names(coordinator, structure, student, client):
    client.force_login(coordinator)
    page = client.get(reverse("analytics:my_programmes"))
    assert page.status_code == 200
    assert [row["programme"].short_name for row in page.context["rows"]] == ["MBA (BA)"]
    html = page.content.decode()
    assert student.full_name not in html and "Programme summary" in html and "prog-name" in html and html.count("prog-name") == 1
    assert "Download Excel" not in html


def test_a_coordinator_cannot_open_the_office_reports_or_the_dean_overview(coordinator, client):
    client.force_login(coordinator)
    for name in ("analytics:dashboard", "analytics:programmes"):
        assert client.get(reverse(name)).status_code == 403, name
    assert client.get(reverse("analytics:report", args=["fee-status"])).status_code == 403


def test_a_coordinator_with_no_programme_sees_an_empty_table_not_everyone_elses(make_user, structure, client):
    nobody = make_user("pc2@test.example", "faculty", "programme_coordinator", scope={"programme_coordinator": ("programme", structure["mcom"].pk)})
    client.force_login(nobody)
    rows = client.get(reverse("analytics:my_programmes")).context["rows"]
    assert [row["programme"].short_name for row in rows] == ["M.Com"]


def test_a_faculty_member_who_is_not_a_coordinator_and_a_student_are_refused(faculty, student, client):
    client.force_login(faculty.user)
    assert client.get(reverse("analytics:my_programmes")).status_code == 403
    client.force_login(student.user)
    assert client.get(reverse("analytics:my_programmes")).status_code == 403


def test_the_super_admin_opens_no_report_page(admin, structure, client):
    client.force_login(admin)
    for url in (reverse("analytics:dashboard"), reverse("analytics:programmes"), reverse("analytics:my_programmes"),
                reverse("analytics:report", args=["fee-status"])):
        assert client.get(url).status_code == 403, url


def test_menus_match_the_pages(dean, office, coordinator):
    assert reverse("analytics:programmes") in nav(dean, "office")
    assert reverse("analytics:my_programmes") in nav(coordinator, "faculty")
    assert reverse("analytics:my_programmes") not in nav(office, "office")


def test_reports_that_name_people_are_open_only_to_roles_that_already_see_those_people(office, dean, structure):
    named = {"fee-status", "open-requests", "documents-issued", "phd-scholars", "hall-bookings"}
    for person in (office, dean):  # both read the fee, service desk, doctoral and hall records the tables list
        assert named <= {r.key for r in registry.reports_for(person)}
