"""The permission matrix (docs/security/permission-matrix.md) is enforced by tests. This file holds the guards and the walk through the
demo personas; the rest is split by what it checks:

    test_matrix_pages.py             every sidebar address, for every role column (and a visitor, and people whose role has ended)
    test_matrix_actions_teaching.py  marks, registers, leave, timetable, electives, structure, catalogue, notices, student lists
    test_matrix_actions_office.py    halls, service desk, fees and waivers, placements, directory records, reports
    test_matrix_actions_cases.py     restricted data, grievances, research ethics, the PhD
    test_matrix_actions_platform.py  modules, approval chains, role grants, account switches, audit log, private files, /cms/, /django-admin/
    matrix_world.py                  one person for each column, and the reader of the matrix document
    matrix_files.py                  a private file of every kind, and one detail page of each kind

The guards below make a new role, a new sidebar address or a changed table fail until somebody decides what the matrix says about it.
"""
import re
from io import StringIO

import pytest
from django.core.management import call_command

from core.demo import PERSONAS
from core.models import Notification, Role, User
from core.modules import registry
from core.permissions import PORTALS, portals_for
from core.roles import ALL_ROLES, ORDINARY_ROLES, PRIVILEGED_ROLES, SENSITIVE_ROLES
from core.seed import POLICIES

from .matrix_world import COLUMNS, ROLE_OF_COLUMN, matrix_rows, roles_text, sign_in
from .test_matrix_pages import PAGE_ROWS, sidebar

# The words the document uses for each role key in its list of columns.
ROLE_WORDS = {"student": "student", "office_bearer": "office bearer", "faculty": "faculty", "programme_coordinator": "programme coordinator",
              "phd_coordinator": "PhD coordinator", "faculty_advisor": "faculty advisor", "grievance_committee": "grievance committee",
              "ethics_committee": "ethics committee", "office_staff": "office staff", "dean": "Dean", "website_editor": "website editor",
              "super_admin": "super admin", "data_protection_officer": "data protection officer"}
# A role with no column of its own. It gives no right the student role does not give, and the document says so ("How the tests check this").
READ_AS = {"class_rep": "S"}


IDS = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\d+")  # an id in an address, to treat all rows of a list alike


def tiers_of(key):
    return [name for name, group in (("ordinary", ORDINARY_ROLES), ("sensitive", SENSITIVE_ROLES), ("privileged", PRIVILEGED_ROLES)) if key in group]


# --- every role is decided -------------------------------------------------------------------------------

def test_every_role_in_the_role_table_has_a_column_in_the_matrix_and_one_tier(roles):
    keys = set(Role.objects.values_list("key", flat=True))
    assert keys == set(roles)  # the shared fixture lists the roles the application knows
    unknown = keys - set(ROLE_WORDS) - set(READ_AS)
    assert not unknown, f"Decide the matrix column of {sorted(unknown)}: add it to docs/security/permission-matrix.md, ROLE_OF_COLUMN and ROLE_WORDS"
    for key in keys:
        assert len(tiers_of(key)) == 1, f"{key} must be in exactly one tier of core/roles.py, it is in {tiers_of(key)}"
    assert keys == ALL_ROLES


def test_the_matrix_document_names_every_role_column_and_every_role_in_its_list(roles):
    text = roles_text()
    for column, key in ROLE_OF_COLUMN.items():
        assert re.search(rf"\b{column} {re.escape(ROLE_WORDS[key])}", text), f"The list of roles in the matrix does not say '{column} {ROLE_WORDS[key]}'"
    assert COLUMNS[0] == "V" and re.search(r"\bV visitor", text)
    assert set(ROLE_OF_COLUMN) | {"V"} == set(COLUMNS)
    for key, column in READ_AS.items():
        assert column in COLUMNS and f"`{key}`" in open_how_the_tests_check_this()


def open_how_the_tests_check_this():
    from .matrix_world import MATRIX_PATH

    text = MATRIX_PATH.read_text(encoding="utf-8")
    return text[text.index("## How the tests check this"):]


def test_every_role_the_code_mentions_is_a_known_role(roles):
    mentioned = set()
    for portal in PORTALS.values():
        mentioned |= set(portal["roles"])
    for module in registry.all():
        for item in module.nav_items():
            mentioned |= set(item.roles)
        for widget in module.widgets():
            mentioned |= set(widget.roles)
        for report in module.reports():
            mentioned |= set(report.roles)
    for _, _, _, steps in POLICIES:
        mentioned |= {role for _, role, _ in steps}
    assert mentioned <= ALL_ROLES, f"Roles the code uses that are in no tier of core/roles.py: {sorted(mentioned - ALL_ROLES)}"


def test_the_matrix_rows_the_page_table_uses_all_exist():
    rows = matrix_rows()
    assert len(rows) > 35
    for name, mapped in PAGE_ROWS.items():
        if mapped is not None:
            assert any(label.startswith(mapped[0]) for label in rows), f"{name} points at a matrix row that is not in the document: {mapped[0]}"


def test_the_django_staff_flag_does_not_give_access():
    help_text = User._meta.get_field("is_staff").help_text
    assert "does not use" in help_text and "role" in help_text and "Can open the website editor" not in help_text


# --- the ten demo personas ------------------------------------------------------------------------------

@pytest.fixture
def demo_world(db, roles, settings):
    """The demo database as `seed_demo` makes it (the public website's pages are left out: they need the page tree migrations make)."""
    settings.FCB = {**settings.FCB, "DEMO_MODE": True}
    keys = [m.key for m in registry.all() if m.key != "website"]
    call_command("seed_demo", "--only", *keys, stdout=StringIO())
    return {p["email"]: User.objects.get(email=p["email"]) for p in PERSONAS}


def test_the_demo_personas_open_their_pages_links_and_notifications_and_the_platform_admin_no_office_page(demo_world, client):
    assert len(demo_world) == 10  # the nine people of the first sheet and the data protection officer
    opened, shown = 0, {}
    for email, user in demo_world.items():
        assert portals_for(user), f"{email} has no portal"
        for portal, items in sidebar(user).items():
            sign_in(client, user, portal)
            for item in {i.url(): i for i in items}.values():
                response = client.get(item.url())
                assert response.status_code == 200, f"{email}: {item.label} ({portal}) answered {response.status_code}"
                opened += 1
                links = [] if email == "office2@fcb.example" else re.findall(r'href="(/(?:portal|files)/[^"#?]*)', response.content.decode())
                for link in links:
                    shown.setdefault((email, link if link.startswith("/files/") else IDS.sub("<id>", link)), (item.url(), link))
    assert opened > 150
    # A page never shows a person a link they cannot open (one link of each shape: a student's page, a fee row, a ticket...).
    # The second office login has the first one's pages, so its links are not walked again.
    for (email, _), (page, link) in sorted(shown.items()):
        sign_in(client, demo_world[email])
        assert client.get(link).status_code < 400, f"{email} is shown a link to {link} on {page} and cannot open it"
    assert len(shown) > 150
    # A notification never links to a page the person it was sent to cannot open.
    notified = 0
    for email, user in demo_world.items():
        sign_in(client, user)
        for link in sorted({n.link for n in Notification.objects.filter(user=user) if n.link}):
            assert client.get(link).status_code == 200, f"{email} has a notification that links to {link}, which they cannot open"
            notified += 1
    assert notified > 40
    # The demo data protection officer reaches the queue from her faculty sidebar, and the persona who does not hold the role does not.
    assert "Requests about data" in {item.label for items in sidebar(demo_world["dpo@fcb.example"]).values() for item in items}
    assert "Requests about data" not in {item.label for items in sidebar(demo_world["faculty@fcb.example"]).values() for item in items}
    # The platform admin persona (super admin and website editor) is refused on every page of the office portal.
    admin = demo_world["admin@fcb.example"]
    assert portals_for(admin) == ["admin"]
    admin_pages = {item.url() for items in sidebar(admin).values() for item in items}
    office_pages = set()
    for email in ("office@fcb.example", "office2@fcb.example", "dean@fcb.example"):
        office_pages |= {item.url() for item in sidebar(demo_world[email])["office"]}
    office_only = sorted(office_pages - admin_pages)  # settings, account and notifications are shared with the admin portal
    assert len(office_only) > 30
    sign_in(client, admin)
    for url in office_only:
        assert client.get(url).status_code == 403, f"The platform admin opened the office page {url}"
