"""Who holds a role right now. The one place that answers "who are the people with this role?".

A role counts only while it is valid: today must fall between `valid_from` and `valid_until` (an empty date means no limit), and
the account must be active. Anything that sends a message to the holders of a role (approvals, grievances, role changes) asks
here, so a role that has ended, or has not started yet, never receives anything. Use it instead of reading `RoleAssignment`.

    from core import roles

    roles.holders("dean")                                    # every active Dean
    roles.holders("programme_coordinator", "programme", pid) # coordinators of one programme
    roles.current(user, "programme_coordinator")             # this person's valid rows for the role
    roles.holds(user, "dean")                                # True or False
"""
from django.db.models import Q
from django.utils import timezone

from .models import RoleAssignment, User

# The three tiers of roles (see docs/security/permission-matrix.md). A role in no tier cannot be given in Settings at all.
ORDINARY_ROLES = frozenset({"student", "office_bearer", "faculty", "faculty_advisor", "class_rep"})
SENSITIVE_ROLES = frozenset({"programme_coordinator", "phd_coordinator", "grievance_committee", "ethics_committee", "website_editor",
                             "data_protection_officer"})
PRIVILEGED_ROLES = frozenset({"office_staff", "dean", "super_admin"})
ALL_ROLES = ORDINARY_ROLES | SENSITIVE_ROLES | PRIVILEGED_ROLES

# Roles that only make sense for one object. The scope type each one must be limited to.
REQUIRED_SCOPE = {"programme_coordinator": "programme"}


def tier_of(role_key):
    """"ordinary", "sensitive" or "privileged" for a role key, and None for a role that is in no tier."""
    if role_key in ORDINARY_ROLES:
        return "ordinary"
    if role_key in SENSITIVE_ROLES:
        return "sensitive"
    if role_key in PRIVILEGED_ROLES:
        return "privileged"
    return None


def valid_today(prefix="", today=None):
    """A Q object for "the role is valid today". `prefix` is the path to the assignment, e.g. "role_assignments__"."""
    today = today or timezone.localdate()
    return (Q(**{f"{prefix}valid_from__isnull": True}) | Q(**{f"{prefix}valid_from__lte": today})) & (
        Q(**{f"{prefix}valid_until__isnull": True}) | Q(**{f"{prefix}valid_until__gte": today})
    )


def assignments(role_key, scope_type=None, scope_id=None, today=None):
    """The valid RoleAssignment rows for a role, optionally limited to one scope type and one object."""
    rows = RoleAssignment.objects.filter(valid_today(today=today), role_id=role_key)
    if scope_type:
        rows = rows.filter(scope_type=scope_type)
        if scope_id not in (None, ""):
            rows = rows.filter(scope_id=str(scope_id))
    return rows


def holders(role_key, scope_type=None, scope_id=None, today=None):
    """Active accounts that hold `role_key` today, as a list of users.

    With `scope_type` (and `scope_id`) only people whose role is limited to that programme, body or hall. Without them, anyone
    who holds the role in any scope. A Django superuser counts as a `super_admin`, as everywhere else.
    """
    ids = assignments(role_key, scope_type, scope_id, today).values("user_id")
    wanted = Q(id__in=ids)
    if role_key == "super_admin" and not scope_type:
        wanted |= Q(is_superuser=True)
    return list(User.objects.filter(wanted, is_active=True).order_by("first_name", "last_name", "email"))


def current(user, role_key):
    """This person's valid assignments of one role, as a list (empty if they do not hold it today)."""
    return list(assignments(role_key).filter(user=user).select_related("role"))


def holds(user, role_key):
    """True if the person holds the role today (the same answer as `user.has_role(role_key)`, read from the database)."""
    if role_key == "super_admin" and user.is_superuser:
        return True
    return assignments(role_key).filter(user=user).exists()


def preload(users, today=None):
    """Read the valid roles of many people in a few queries and keep them on each user (the cache `user.has_role` reads).

    Use it before asking `user.has_role` or `accounts.can_manage` about hundreds of people, so each question costs no query. Returns
    the users as a list. The roles are read once: call `user.clear_role_cache()` if a role changes afterwards.
    """
    users = list(users)
    found = {user.pk: [] for user in users}
    unended = {user.pk: [] for user in users}  # valid today, plus the ones that start later (`user.holds_or_will_hold`)
    ids = list(found)
    day = today or timezone.localdate()
    for start in range(0, len(ids), 500):  # a few hundred at a time keeps the query small on every database
        chunk = ids[start:start + 500]
        for row in RoleAssignment.objects.filter(valid_today(today=today), user_id__in=chunk).select_related("role"):
            found[row.user_id].append(row)
            unended[row.user_id].append(row)
        for row in RoleAssignment.objects.filter(user_id__in=chunk, valid_from__gt=day).filter(Q(valid_until__isnull=True) | Q(valid_until__gte=day)):
            unended[row.user_id].append(row)
    for user in users:
        user._role_cache = found[user.pk]
        user._unended_cache = unended[user.pk]
    return users
