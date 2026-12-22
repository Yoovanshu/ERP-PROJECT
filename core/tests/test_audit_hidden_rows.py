"""Conduct complaints, rights requests, nominees and consents stay in the audit log, but only the roles that may read the record are shown them.

The audit page and a person's page are open to office staff, the Dean and the platform administrator. They must not learn from them who
filed a conduct complaint or asked for erasure. Summaries no longer carry the category of a grievance or the kind of a request.
"""
import pytest
from django.apps import apps
from django.urls import reverse

from core import audit_access
from core.models import AuditEvent, User
from modules.grievance import services as grievance
from modules.privacy import nominees, rights, services as privacy


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin")


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean")


@pytest.fixture
def committee(make_user):
    return make_user("committee@test.example", "faculty", "grievance_committee")


@pytest.fixture
def officer(make_user):
    return make_user("dpo@test.example", "office_staff", "data_protection_officer", first_name="Dilip")


@pytest.fixture
def filed(student):
    """A named student's conduct complaint, an erasure request and a nominee."""
    grievance.submit("conduct", "Harassment by a senior", "A senior keeps following me after class and sends messages.", user=student.user)
    rights.open_request(student.user, "erasure", "Please erase my data, I am leaving")
    nominees.name_nominee(student.user, "Parent Person", "parent@test.example")
    return student


def see(client, person, url):
    client.force_login(person)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    return client.get(url).content.decode()


def test_the_rows_are_in_the_log_and_name_no_category_or_kind(filed):
    rows = AuditEvent.objects.filter(object_type__in=audit_access.READERS)
    types = set(rows.values_list("object_type", flat=True))
    assert {"grievance.Grievance", "privacy.RightsRequest", "privacy.Nominee"} <= types
    text = " ".join(f"{row.summary} {row.changes}" for row in rows).lower()
    assert "conduct" not in text and "harassment" not in text and "erasure" not in text


@pytest.mark.parametrize("who", ["office", "admin"])
def test_office_staff_and_the_super_admin_do_not_see_them_on_the_audit_page(who, filed, office, admin, client):
    person = {"office": office, "admin": admin}[who]
    page = see(client, person, reverse("core:settings_audit"))
    for word in ("Grievance GR-", "Rights request RR-", "Nominee"):
        assert word not in page, word
    for row in AuditEvent.objects.filter(object_type__in=audit_access.READERS):
        assert row.summary not in page
    searched = see(client, person, reverse("core:settings_audit") + "?q=Rights+request")
    assert "RR-" not in searched
    searched = see(client, person, reverse("core:settings_audit") + "?q=grievance")
    assert "GR-" not in searched


def test_the_page_of_the_student_does_not_show_them_to_office_staff_or_the_admin(filed, office, admin, client):
    url = reverse("core:settings_person", args=[filed.user.pk])
    for person in (office, admin):
        page = see(client, person, url)
        assert "Grievance GR-" not in page and "Rights request RR-" not in page and "Nominee named" not in page


def test_the_dean_sees_the_conduct_complaint_but_not_the_rights_request(filed, dean, client):
    page = see(client, dean, reverse("core:settings_audit"))
    assert "Grievance GR-" in page and "Rights request RR-" not in page and "Nominee named" not in page
    assert "Grievance GR-" in see(client, dean, reverse("core:settings_person", args=[filed.user.pk]))


def test_the_data_protection_officer_sees_the_rights_request_and_the_nominee(filed, officer, client):
    page = see(client, officer, reverse("core:settings_audit"))
    assert "Rights request RR-" in page and "Nominee named" in page and "Grievance GR-" not in page


def test_the_grievance_committee_and_the_ethics_committee_read_their_own_rows(filed, committee, make_user):
    ethics = make_user("ethics@test.example", "faculty", "ethics_committee")
    rows = AuditEvent.objects.all()
    assert audit_access.visible_events(committee, rows).filter(object_type="grievance.Grievance").exists()
    assert not audit_access.visible_events(committee, rows).filter(object_type="privacy.RightsRequest").exists()
    assert "grievance.EthicsApplication" not in audit_access.hidden_types(ethics)
    assert "grievance.Grievance" in audit_access.hidden_types(ethics)


def test_a_role_that_has_ended_reads_nothing(filed, make_user):
    from core import services as role_services
    from core.models import RoleAssignment

    former = make_user("former@test.example", "faculty", "data_protection_officer")
    assert "privacy.RightsRequest" not in audit_access.hidden_types(former)
    assignment = RoleAssignment.objects.get(user=former, role_id="data_protection_officer")
    role_services.end_role(assignment, by=None)
    former = User.objects.get(pk=former.pk)
    assert "privacy.RightsRequest" in audit_access.hidden_types(former)


def test_the_maintainer_admin_list_leaves_them_out_too(filed, client):
    maintainer = User.objects.create_superuser(email="maintainer@test.example", password="fcb-test-2026", first_name="Mina")
    client.force_login(maintainer)
    page = client.get("/django-admin/core/auditevent/").content.decode()
    assert "GR-" not in page and "RR-" not in page
    assert AuditEvent.objects.filter(object_type="grievance.Grievance").exists()  # still in the log


def test_every_object_type_in_the_list_is_a_real_model():
    for label in audit_access.READERS:
        assert apps.get_model(label)


def test_ordinary_rows_are_shown_to_everyone(filed, office, client):
    assert audit_access.visible_events(office, AuditEvent.objects.all()).exclude(object_type__in=audit_access.READERS).count() == \
        AuditEvent.objects.exclude(object_type__in=audit_access.READERS).count()
