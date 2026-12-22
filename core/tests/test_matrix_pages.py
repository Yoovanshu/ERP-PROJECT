"""The permission matrix, page by page: every sidebar address opens for the person who is shown it, and is refused to everyone the matrix
leaves out.

For every portal, `registry.nav_for(user, portal)` gives each person's sidebar. Two checks run on those addresses:
(a) every address in a person's own sidebar answers 200 for them, so the menu never offers a page the view refuses;
(b) every address that is in ANY person's sidebar is refused (403, or the sign-in page for a visitor) to each person whose role columns
    say "-" for the kind of data the page shows. Addresses with an id in them (a ticket, a student) are checked in the action tests.
`PAGE_ROWS` is the table that says which row of docs/security/permission-matrix.md each address belongs to. A sidebar address that is not
in the table fails the test, so a new page cannot ship without a decision about who may open it.
"""
import re

import pytest

from core.modules import registry
from core.permissions import portals_for

from .matrix_files import OTHERS as OTHERS_KIND, detail_pages, private_files
from .matrix_world import may_open, matrix_row, sign_in

OWN, OTHERS = "own", "others"  # a page of the viewer's own records, or a page that lists other people's records
PORTAL = None  # a portal home, the account page or the notices list: open to anyone who holds the portal, not data of a matrix row

# url name -> (label of the matrix row, OWN or OTHERS). With OTHERS, a column whose cell says only "own ..." does not count as access.
PAGE_ROWS = {
    # student portal and the pages the student portal shares
    "academics:my_subjects": ("Student master record", OWN),
    "assessments:mine": ("Marks (enter, release)", OWN),
    "attendance:mine": ("Attendance registers", OWN),
    "bookings:mine": ("Halls and hall requests", OWN),
    "electives:mine": ("Elective windows and allocation", OWN),
    "fees:mine": ("Fee schedules and records", OWN),
    "grievance:ethics": ("Ethics applications", OWN),
    "grievance:mine": ("Grievances (general)", OWN),
    "notices:inbox": ("Portal notices", OWN),
    "phd:mine": ("PhD journey and progress reports", OWN),
    "profiles:mine": ("Student master record", OWN),
    "services:desk": ("Service desk requests", OWN),
    "services:id_card": ("Issued documents, revoke", OWN),
    "timetable:mine": ("Published timetable and classes", OWN),
    # faculty portal
    "academics:my_teaching": ("Published timetable and classes", OWN),
    "analytics:my_programmes": ("Reports and analytics", OTHERS),
    "assessments:teaching": ("Marks (enter, release)", OTHERS),
    "attendance:faculty": ("Attendance registers", OTHERS),
    "attendance:programme": ("Attendance registers", OTHERS),
    "bookings:approvals": ("Halls and hall requests", OTHERS),
    "grievance:ethics_queue": ("Ethics applications", OTHERS),
    "grievance:queue": ("Grievances (general)", OTHERS),
    "people:my_profile": ("Faculty and staff directory records", OWN),
    "phd:supervision": ("PhD journey and progress reports", OTHERS),
    # shared by the faculty and office portals
    "assessments:office": ("Marks (enter, release)", OTHERS),
    "attendance:leave_approvals": ("Leave requests", OTHERS),
    "electives:windows": ("Elective windows and allocation", OTHERS),
    "people:students": ("Coordinator student list", OTHERS),
    "phd:awards": ("PhD award", OTHERS),
    "phd:office": ("PhD journey and progress reports", OTHERS),
    "timetable:versions": ("Timetable drafts", OTHERS),
    # office portal
    "academics:calendar": ("Course catalogue and academic calendar", OTHERS),
    "academics:courses": ("Course catalogue and academic calendar", OTHERS),
    "academics:offerings": ("Academic structure", OTHERS),
    "academics:structure": ("Academic structure", OTHERS),
    "analytics:dashboard": ("Reports and analytics", OTHERS),
    "analytics:programmes": ("Reports and analytics", OTHERS),
    "attendance:office": ("Attendance registers", OTHERS),
    "bookings:bodies": ("Halls and hall requests", OTHERS),
    "bookings:office": ("Halls and hall requests", OTHERS),
    "fees:exams": ("Fee schedules and records", OTHERS),
    "fees:office": ("Fee schedules and records", OTHERS),
    "fees:waivers": ("Fee waiver", OTHERS),
    "notices:manage": ("Portal notices", OTHERS),
    "people:faculty": ("Faculty and staff directory records", OTHERS),
    "people:import": ("Student master record", OTHERS),
    "people:import_faculty": ("Accounts: bulk onboarding", OTHERS),
    "people:new_year": ("Accounts: bulk onboarding", OTHERS),
    "placements:office": ("Placement figures", OTHERS),
    "profiles:forms": ("Profile Builder forms", OTHERS),
    "profiles:verification": ("Student master record", OTHERS),
    "services:cards": ("Issued documents, revoke", OTHERS),
    "services:queue": ("Service desk requests", OTHERS),
    "services:types": ("Letter templates, service types", OTHERS),
    "spaces:halls": ("Halls and hall requests", OTHERS),
    # settings (office, the Dean and the platform admin)
    "core:account_requests": ("Accounts: reset someone's two-step sign-in", OTHERS),
    "core:settings_approvals": ("Approval chains", OTHERS),
    "core:settings_audit": ("Audit log", OTHERS),
    "core:settings_leavers": ("Accounts: offboard a leaver", OTHERS),
    "core:settings_modules": ("Module switches", OTHERS),
    "core:settings_people": ("Accounts: invite S, F, OB, FA", OTHERS),
    # every portal
    "privacy:my_data": ("My data and rights requests (own)", OWN),
    "privacy:queue": ("Rights request queue (DPO)", OTHERS),
    "core:account": PORTAL, "core:notifications": PORTAL,
    "portals:student": PORTAL, "portals:faculty": PORTAL, "portals:office": PORTAL, "portals:admin": PORTAL,
}


def sidebar(user):
    """{portal: [NavItem, ...]} for each portal this person holds."""
    return {portal: [item for _, items in registry.nav_for(user, portal) for item in items] for portal in portals_for(user)}


def everyone(world):
    """The people with an account, with their sidebars."""
    return [(key, person, sidebar(person.user)) for key, person in world.people.items() if person.user is not None]


def all_addresses(world):
    """{url name: (url, portal)} for every address in any person's sidebar."""
    found = {}
    for _, _, menus in everyone(world):
        for portal, items in menus.items():
            for item in items:
                found.setdefault(item.url_name, (item.url(), portal))
    return found


def test_every_sidebar_address_opens_for_the_person_who_is_shown_it(world, client):
    opened = 0
    for key, person, menus in everyone(world):
        for portal, items in menus.items():
            sign_in(client, person.user, portal)
            for item in {i.url(): i for i in items}.values():
                assert item.url() != "#", f"{key}: {item.url_name} has no address"
                assert client.get(item.url()).status_code == 200, f"{key}: {item.label} ({portal}) is in the sidebar but the page is refused"
                opened += 1
    assert opened > 150  # a world with many people and real sidebars


def test_every_sidebar_address_has_a_row_in_the_matrix_table(world):
    missing = sorted(set(all_addresses(world)) - set(PAGE_ROWS))
    assert not missing, f"These sidebar addresses need a row of docs/security/permission-matrix.md in PAGE_ROWS: {missing}"
    for name, mapped in PAGE_ROWS.items():
        if mapped is not PORTAL:
            matrix_row(mapped[0])  # fails when the row was renamed or removed from the document


def test_a_page_is_refused_to_every_role_the_matrix_leaves_out(world, client):
    refused = checked = 0
    for name, (url, _) in sorted(all_addresses(world).items()):
        mapped = PAGE_ROWS[name]
        if mapped is PORTAL:
            continue
        row = matrix_row(mapped[0])
        for key, person in world.people.items():
            if person.user is None or may_open(person, row, others_only=mapped[1] == OTHERS):
                continue
            sign_in(client, person.user)
            status = client.get(url).status_code
            assert status == 403, f"{key} has no column for '{mapped[0]}' but {name} answered {status}"
            refused += 1
        checked += 1
    assert checked > 40 and refused > 400


def test_a_visitor_is_sent_to_sign_in_from_every_sidebar_address(world, client):
    sign_in(client, None)
    for name, (url, _) in all_addresses(world).items():
        response = client.get(url)
        assert response.status_code == 302 and response["Location"].startswith("/accounts/login/"), f"{name} did not ask the visitor to sign in"


@pytest.mark.parametrize("portal", ["student", "faculty", "office", "admin"])
def test_a_portal_home_opens_only_for_people_who_hold_the_portal(world, client, portal):
    for key, person in world.people.items():
        if person.user is None:
            continue
        sign_in(client, person.user)
        status = client.get(f"/portal/{portal}/").status_code
        assert (status == 200) is (portal in portals_for(person.user)), f"{key}: /portal/{portal}/ answered {status}"


def test_the_platform_admin_and_the_website_editor_have_no_office_page(world):
    for key in ("super_admin", "website_editor"):
        assert "office" not in portals_for(world.people[key].user)
    assert portals_for(world.people["super_admin"].user) == ["admin"] and portals_for(world.people["website_editor"].user) == []


def test_people_whose_role_has_ended_keep_no_page_of_that_role(world):
    for key in ("ended_coordinator", "ended_phd_coordinator", "ended_grievance_committee", "ended_ethics_committee"):
        menu = {item.url_name for items in sidebar(world.people[key].user).values() for item in items}
        assert not menu & {"analytics:my_programmes", "attendance:leave_approvals", "attendance:programme", "phd:awards", "phd:office",
                           "grievance:queue", "grievance:ethics_queue", "timetable:versions", "electives:windows", "people:students"}, key
    for key in ("ended_office_staff", "ended_dean"):
        assert portals_for(world.people[key].user) == []


def test_a_detail_page_is_refused_to_every_role_the_matrix_leaves_out(world, client):
    """The pages with an id in the address: a person whose columns say "-" for the row is refused, except the owner or the named
    supervisor of that very record (their object-level rules are checked in the action tests and in each module)."""
    pages = detail_pages(world)
    assert len(pages) > 25
    refused = 0
    for name, url, label, kind, exceptions in pages:
        row = matrix_row(label)
        for key, person in world.people.items():
            if person.user is None or key in exceptions or may_open(person, row, others_only=kind == OTHERS_KIND):
                continue
            sign_in(client, person.user)
            status = client.get(url).status_code
            assert status in (403, 404), f"{key} has no column for '{label}' but {name} answered {status}"
            refused += 1
    assert refused > 300


def test_a_visitor_is_sent_to_sign_in_from_every_detail_page(world, client):
    sign_in(client, None)
    for name, url, *_ in detail_pages(world):
        response = client.get(url)
        assert response.status_code == 302 and response["Location"].startswith("/accounts/login/"), name


def test_quick_find_offers_each_person_only_pages_that_open_for_them(world, client):
    """Quick-find is another way to a record: every address it offers must open for the person it is offered to, and the people with
    no portal (the website editor, someone whose role ended) are offered nothing."""
    private_files(world)  # a ticket, a scholar, a fee record, a leave request, an ethics application, a document for it to find
    queries = ("Asha", "Meera", "Test", "MBA", "Marks", "Pressure", "Saving", "Talk", "FCB", "LV-", "BK-", "GR-", "ETH", "Bonafide", "Omar", "Ravi")
    offered = 0
    for key, person in world.people.items():
        if person.user is None:
            continue
        sign_in(client, person.user)
        addresses = set()
        for query in queries:
            addresses |= set(re.findall(r'href="(/portal/[^"#]*)"', client.get("/portal/find/", {"q": query}).content.decode()))
        for address in sorted(addresses):
            assert client.get(address).status_code == 200, f"{key} is offered {address} but cannot open it"
        if not portals_for(person.user):
            assert not addresses, f"{key} has no portal but is offered {sorted(addresses)}"
        offered += len(addresses)
    assert offered > 40
