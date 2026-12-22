"""The data protection officer in the permission matrix (docs/security/permission-matrix.md): the document and the code agree."""
import pytest
from django.core.exceptions import PermissionDenied

from core import personal_data, services
from core.models import Role
from core.roles import SENSITIVE_ROLES, tier_of

from .matrix_world import COLUMNS, cell_allows, matrix_row

ROLE = "data_protection_officer"
ANONYMISE = "Personal data: anonymise one person"


def test_the_role_exists_is_in_the_sensitive_tier_and_has_a_column():
    assert ROLE in SENSITIVE_ROLES and tier_of(ROLE) == "sensitive"
    assert COLUMNS[-1] == "DPO"


def test_the_role_is_given_by_the_dean_or_the_platform_admin_and_not_by_office_staff(world):
    target = world.make_user("target@test.example", "faculty", first_name="Tara")
    assert services.can_grant(world.cast.dean, ROLE, target) and services.can_grant(world.cast.admin, ROLE, target)
    assert not services.can_grant(world.cast.office, ROLE, target)
    assert not services.can_grant(world.cast.dean, ROLE, world.cast.dean)  # nobody gives themselves a role
    assert Role.objects.filter(key=ROLE).exists()


def test_only_the_officer_column_may_anonymise_in_the_document_and_in_the_code(world):
    row = matrix_row(ANONYMISE)
    assert [column for column in COLUMNS if cell_allows(row[column])] == ["DPO"] and row["DPO"].startswith("Ap")
    assert "never their own account" in row["DPO"] and "last active super admin" in row["DPO"]
    for key, person in world.people.items():
        if person.user is None:
            continue
        target = world.make_user(f"target-{key}@test.example", "student", first_name="Target")
        if "DPO" in person.columns:
            personal_data.anonymise_person(target, "Request of the person", person.user)
            assert personal_data.is_anonymised(target.__class__.objects.get(pk=target.pk)), key
        else:
            with pytest.raises(PermissionDenied):
                personal_data.anonymise_person(target, "Request of the person", person.user)
            assert not personal_data.is_anonymised(target.__class__.objects.get(pk=target.pk)), key


def test_the_officer_reads_the_inventory_and_the_dean_may_too_and_nobody_else_in_the_document():
    row = matrix_row("Data inventory, retention schedule and retention reviews")
    assert [column for column in COLUMNS if cell_allows(row[column])] == ["D", "DPO"]
    assert row["DPO"].startswith("R, Ap") and "changes nothing" in row["DPO"]


@pytest.mark.parametrize("label", ["Student master record", "Marks (enter, release)", "Private files", "Grievances (general)"])
def test_the_officer_has_no_general_access_to_records_only_what_one_request_needs(label):
    cell = matrix_row(label)["DPO"]
    assert cell.startswith("-") and "per request" in cell


def test_the_officer_never_reads_restricted_answers_and_the_audit_log_stays_closed_to_the_role():
    assert matrix_row("Restricted fields")["DPO"].startswith("- (never")
    assert matrix_row("Audit log")["DPO"] == "-"
