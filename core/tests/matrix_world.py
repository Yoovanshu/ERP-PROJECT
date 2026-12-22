"""The world the permission matrix tests run in, and the reader of the matrix document itself.

`build_world` makes one person for each role column of `docs/security/permission-matrix.md` on a small seeded world (the root `conftest.py`
structure and the teaching cast of `modules/academics/tests/cast.py`), plus people whose role has ended. Each `Person` knows which matrix
columns they stand for, so a test can ask the document, not a copy of it, whether a page or an action should be open to them:

    world.people["dean"].columns        {"D"}
    row = matrix_row("Leave requests")  {"V": "-", "S": "own W", ..., "PC": "scope Ap", ...}
    cell_allows(row["S"])               True for any cell that is not "-"
"""
import datetime
import re
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings
from django.utils import timezone

MATRIX_PATH = Path(settings.BASE_DIR) / "docs" / "security" / "permission-matrix.md"
COLUMNS = ["V", "S", "OB", "F", "PC", "PhC", "FA", "GC", "EC", "O", "D", "WE", "A", "DPO"]

# The role key behind each column of the matrix (V, the visitor, has no account) and the words the document uses for it.
ROLE_OF_COLUMN = {"S": "student", "OB": "office_bearer", "F": "faculty", "PC": "programme_coordinator", "PhC": "phd_coordinator",
                  "FA": "faculty_advisor", "GC": "grievance_committee", "EC": "ethics_committee", "O": "office_staff", "D": "dean",
                  "WE": "website_editor", "A": "super_admin", "DPO": "data_protection_officer"}


# --- the matrix document -------------------------------------------------------------------------------

def _section(title):
    text = MATRIX_PATH.read_text(encoding="utf-8")
    found = re.search(rf"(?ms)^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text)
    assert found, f"The matrix document has no section called {title!r}"
    return found.group(1)


def roles_text():
    """The paragraph of the document that lists the role columns."""
    return _section("Roles (columns)")


def matrix_rows():
    """{row label: {column: cell text}} for every row of the main matrix table."""
    rows = {}
    for line in _section("Matrix").splitlines():
        if not line.startswith("|") or set(line) <= set("|- "):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells[0] == "Data or action":
            assert cells[1:] == COLUMNS, "The matrix columns changed: update COLUMNS in core/tests/matrix_world.py"
            continue
        assert len(cells) == len(COLUMNS) + 1, f"A matrix row has {len(cells)} cells, expected {len(COLUMNS) + 1}: {cells[0]}"
        rows[cells[0]] = dict(zip(COLUMNS, cells[1:]))
    return rows


def matrix_row(prefix):
    """The one matrix row whose label starts with `prefix` (fails if none, or more than one)."""
    found = [label for label in matrix_rows() if label.startswith(prefix)]
    assert len(found) == 1, f"{prefix!r} matches {len(found)} matrix rows: {found}"
    return matrix_rows()[found[0]]


def cell_allows(cell, others_only=False):
    """True when a matrix cell gives the column any access. "-" (and "- (nobody, ever)") give none. With `others_only`, a cell that
    starts with "own" (only their own data) does not count: it is for a page that lists other people's records."""
    cell = cell.strip()
    if cell.startswith("-"):
        return False
    return not (others_only and cell.startswith("own"))


def may_open(person, row, others_only=False):
    """True when the matrix gives any column this person stands for some access to the row."""
    return any(cell_allows(row[column], others_only) for column in person.columns)


# --- the people ------------------------------------------------------------------------------------------

class Person(SimpleNamespace):
    """One account (None for the visitor) and the matrix columns it stands for. A faculty-based role stands for F as well, because the
    person is a faculty member who also holds the role."""


def build_world(make_user, structure, faculty, student, venue):
    """Create everyone and return a namespace: `cast` (the teaching cast), `people` (key -> Person), `body`, `venue`, and the others."""
    from core.models import RoleAssignment
    from core.seed import seed_policies
    from modules.academics.tests.cast import make_cast
    from modules.bookings import services as bookings
    from modules.bookings.models import StudentBody
    from modules.fees.seed import seed_policy as seed_fee_chain
    from modules.people.models import Faculty, Student
    from modules.phd.seed import seed_policy as seed_phd_chain

    seed_policies()
    seed_fee_chain()
    seed_phd_chain()
    cast = make_cast(make_user, structure, faculty, student)
    body = StudentBody.objects.create(name="Analytics Committee", kind="committee")
    bearer = Student.objects.create(user=make_user("bearer@test.example", "student", first_name="Omar"), student_type_id="MBA", programme=structure["programme"],
                                    batch=structure["batch"], section=structure["section"], full_name="Omar Bearer", status="active", classifier_confirmed=True)
    bookings.add_member(body, bearer, "convenor")
    advisor_user = make_user("advisor@test.example", "faculty", first_name="Anita")
    advisor = Faculty.objects.create(user=advisor_user, title="Dr.", full_name="Anita Advisor", designation="professor", is_public=False)
    bookings.set_advisor(body, advisor)
    yesterday = timezone.localdate() - datetime.timedelta(days=1)

    def ended(email, role, *base):
        person = make_user(email, *base, role)
        RoleAssignment.objects.filter(user=person, role_id=role).update(valid_until=yesterday)
        person.clear_role_cache()
        return person

    ended_programme = RoleAssignment.objects.filter(user=cast.ended_coordinator, role_id="programme_coordinator").first()
    assert ended_programme.valid_until == yesterday
    people = {
        "visitor": Person(user=None, columns={"V"}),
        "student": Person(user=cast.student.user, columns={"S"}),
        "office_bearer": Person(user=bearer.user, columns={"S", "OB"}),
        "faculty": Person(user=cast.instructor.user, columns={"F"}),
        "programme_coordinator": Person(user=cast.coordinator, columns={"F", "PC"}),
        "phd_coordinator": Person(user=make_user("phdc@test.example", "faculty", "phd_coordinator", first_name="Priya"), columns={"F", "PhC"}),
        "faculty_advisor": Person(user=advisor_user, columns={"F", "FA"}),
        "grievance_committee": Person(user=make_user("gc@test.example", "faculty", "grievance_committee", first_name="Gita"), columns={"F", "GC"}),
        "ethics_committee": Person(user=make_user("ec@test.example", "faculty", "ethics_committee", first_name="Esha"), columns={"F", "EC"}),
        "office_staff": Person(user=cast.office, columns={"O"}),
        "dean": Person(user=cast.dean, columns={"D"}),
        "website_editor": Person(user=make_user("editor@test.example", "website_editor", first_name="Wanda"), columns={"WE"}),
        "super_admin": Person(user=cast.admin, columns={"A"}),
        "data_protection_officer": Person(user=make_user("dpo@test.example", "faculty", "data_protection_officer", first_name="Dipti"), columns={"F", "DPO"}),
        # people whose role has ended hold only what they still hold: the faculty role, or nothing
        "ended_coordinator": Person(user=cast.ended_coordinator, columns={"F"}),
        "ended_phd_coordinator": Person(user=ended("ended-phdc@test.example", "phd_coordinator", "faculty"), columns={"F"}),
        "ended_grievance_committee": Person(user=ended("ended-gc@test.example", "grievance_committee", "faculty"), columns={"F"}),
        "ended_ethics_committee": Person(user=ended("ended-ec@test.example", "ethics_committee", "faculty"), columns={"F"}),
        "ended_office_staff": Person(user=ended("ended-office@test.example", "office_staff"), columns=set()),
        "ended_dean": Person(user=ended("ended-dean@test.example", "dean"), columns=set()),
    }
    return SimpleNamespace(cast=cast, people=people, body=body, advisor=advisor, bearer=bearer, venue=venue, structure=structure,
                           student=student, faculty=faculty, make_user=make_user)


def sign_in(client, user, portal=None):
    """Sign the test browser in as `user` (no password), past the two-step gate, and optionally choose the portal. `None` signs out."""
    client.logout()
    if user is None:
        return
    client.force_login(user)
    session = client.session
    session["two_step_ok"] = True
    if portal:
        session["portal"] = portal
    session.save()
