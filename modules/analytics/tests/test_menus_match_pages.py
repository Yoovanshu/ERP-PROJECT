"""Menus and pages agree for the office modules: every sidebar entry a person sees opens for them (nothing the menu offers is refused),
and the pages that a role is refused do not appear in its menu."""
import pytest
from django.urls import reverse

from core.modules import registry
from core.permissions import portals_for
from modules.bookings import services as bookings
from modules.bookings.models import StudentBody

APPS = {"fees", "services", "profiles", "grievance", "phd", "placements", "notices", "bookings", "spaces", "analytics"}


def mine(items):
    return [item for item in items if item.url_name.split(":")[0] in APPS]


def menu(user):
    """{portal: [NavItem, ...]} for the office modules, for every portal the person has."""
    return {portal: mine(item for _, items in registry.nav_for(user, portal) for item in items) for portal in portals_for(user)}


@pytest.fixture
def people(make_user, student, faculty, structure):
    body = StudentBody.objects.create(name="Analytics Committee", kind="committee")
    bookings.set_advisor(body, faculty)
    from modules.phd.models import PhDScholar, Supervision

    from modules.people.models import Student

    bearer = Student.objects.create(user=make_user("ob@test.example", "student", "office_bearer", scope={"office_bearer": ("student_body", body.pk)}),
                                    student_type_id="MBA", programme=structure["programme"], batch=structure["batch"], section=structure["section"],
                                    full_name="Omar Bearer", status="active", classifier_confirmed=True)
    scholar = PhDScholar.objects.create(student=student, stage="research")
    Supervision.objects.create(scholar=scholar, faculty=faculty, role="supervisor")
    return {
        "office staff": make_user("office1@test.example", "office_staff"),
        "dean": make_user("dean@test.example", "dean"),
        "student and scholar": student.user,
        "teacher, advisor and supervisor": faculty.user,
        "grievance committee": make_user("gc@test.example", "faculty", "grievance_committee"),
        "ethics committee": make_user("ec@test.example", "faculty", "ethics_committee"),
        "phd coordinator": make_user("pc1@test.example", "faculty", "phd_coordinator"),
        "programme coordinator": make_user("pc2@test.example", "faculty", "programme_coordinator",
                                           scope={"programme_coordinator": ("programme", structure["programme"].pk)}),
        "office bearer": bearer.user,
    }


def test_every_menu_entry_opens_for_the_person_who_sees_it(people, client):
    for label, person in people.items():
        for portal, items in menu(person).items():
            client.force_login(person)
            session = client.session
            session["portal"] = portal
            session.save()
            for item in items:
                assert client.get(item.url()).status_code == 200, f"{label}: {item.label} ({portal}) is in the menu but the page is refused"


def test_the_super_admin_has_no_entry_for_any_office_module(make_user):
    admin = make_user("admin@test.example", "super_admin")
    assert menu(admin) == {"admin": []}


def test_pages_that_a_role_is_refused_are_not_in_its_menu(people, client):
    office, dean = people["office staff"], people["dean"]
    names = {p: [i.url_name for i in items] for p, items in menu(office).items()}
    assert "analytics:programmes" not in names["office"] and "phd:awards" not in names["office"] and "grievance:ethics_queue" not in names["office"]
    names = {p: [i.url_name for i in items] for p, items in menu(dean).items()}
    assert "services:cards" not in names["office"]  # the Dean does not print cards
    for url_name in ("analytics:programmes", "phd:awards", "grievance:ethics_queue", "fees:waivers"):
        assert url_name in names["office"]


def test_the_menus_offer_the_new_pages_to_the_roles_that_own_them(people):
    def names(who, portal):
        return [i.url_name for i in menu(people[who]).get(portal, [])]

    assert "phd:awards" in names("phd coordinator", "faculty") and "grievance:ethics_queue" in names("ethics committee", "faculty")
    assert "analytics:my_programmes" in names("programme coordinator", "faculty") and "grievance:queue" in names("grievance committee", "faculty")
    assert "bookings:approvals" in names("teacher, advisor and supervisor", "faculty") and "grievance:ethics" in names("student and scholar", "student")
    assert "bookings:mine" in names("office staff", "office") and "services:cards" in names("office staff", "office")
    assert reverse("fees:mine") in [i.url() for i in menu(people["student and scholar"])["student"]]
