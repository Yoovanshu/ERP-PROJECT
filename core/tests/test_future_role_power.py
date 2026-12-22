"""Who may switch off, offboard or resend the link of an account is judged by every role the account has not yet lost: one that starts tomorrow counts."""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from core import accounts, lifecycle, roles, services
from core.models import RoleAssignment, User


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin")


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean")


@pytest.fixture
def clerk(make_user):
    return make_user("clerk@test.example", "office_staff")


def tomorrow():
    return timezone.localdate() + datetime.timedelta(days=1)


def person_with_future(make_user, admin, key, email="incoming@test.example"):
    person = make_user(email, "faculty")
    services.assign_role(person, key, valid_from=tomorrow(), by=admin)
    return User.objects.get(pk=person.pk)


def test_office_staff_cannot_manage_or_offboard_someone_whose_dean_role_starts_tomorrow(clerk, admin, make_user):
    incoming = person_with_future(make_user, admin, "dean")
    assert services.can_grant(clerk, "dean", incoming) is False
    allowed, reason = accounts.can_manage(clerk, incoming)
    assert allowed is False and reason
    with pytest.raises(PermissionDenied):
        lifecycle.offboard(incoming, clerk, "Left the department")
    with pytest.raises(PermissionDenied):
        accounts.switch_active(clerk, incoming)
    incoming.refresh_from_db()
    assert incoming.is_active and RoleAssignment.objects.get(user=incoming, role_id="dean").valid_until is None


def test_office_staff_cannot_manage_someone_whose_committee_role_starts_tomorrow(clerk, admin, make_user):
    incoming = person_with_future(make_user, admin, "grievance_committee")
    assert accounts.can_manage(clerk, incoming)[0] is False


def test_the_dean_cannot_manage_someone_whose_dean_or_super_admin_role_starts_tomorrow_but_can_when_it_is_a_committee_role(dean, admin, make_user):
    future_dean = person_with_future(make_user, admin, "dean", "future-dean@test.example")
    future_admin = person_with_future(make_user, admin, "super_admin", "future-admin@test.example")
    future_committee = person_with_future(make_user, admin, "grievance_committee", "future-committee@test.example")
    assert accounts.can_manage(dean, future_dean)[0] is False
    assert accounts.can_manage(dean, future_admin)[0] is False
    assert accounts.can_manage(dean, future_committee) == (True, "")


def test_the_super_admin_can_still_manage_a_person_with_a_future_role(admin, make_user):
    incoming = person_with_future(make_user, admin, "dean")
    assert accounts.can_manage(admin, incoming) == (True, "")
    lifecycle.offboard(incoming, admin, "Left the department")
    incoming.refresh_from_db()
    assert not incoming.is_active


def test_office_staff_still_manage_an_ordinary_account_and_one_whose_sensitive_role_has_ended(clerk, admin, make_user):
    ordinary = make_user("ordinary@test.example", "faculty")
    former = make_user("former@test.example", "faculty")
    role = services.assign_role(former, "grievance_committee", by=admin)
    role.valid_until = timezone.localdate() - datetime.timedelta(days=1)
    role.save()
    former = User.objects.get(pk=former.pk)
    assert accounts.can_manage(clerk, ordinary) == (True, "")
    assert accounts.can_manage(clerk, former) == (True, "")


def test_a_future_role_does_not_give_the_person_any_power_today(admin, make_user):
    incoming = person_with_future(make_user, admin, "dean")
    assert not incoming.has_role("dean") and incoming.holds_or_will_hold("dean")
    assert accounts.can_manage(incoming, make_user("other@test.example", "faculty")) == (False, "You do not have access to this.")


def test_preloaded_people_answer_without_a_query(clerk, admin, make_user, django_assert_num_queries):
    people = [person_with_future(make_user, admin, "dean", "p1@test.example"), make_user("p2@test.example", "faculty")]
    people = roles.preload([User.objects.get(pk=p.pk) for p in people])
    clerk = roles.preload([User.objects.get(pk=clerk.pk)])[0]
    with django_assert_num_queries(0):
        answers = [accounts.can_manage(clerk, p)[0] for p in people]
    assert answers == [False, True]
