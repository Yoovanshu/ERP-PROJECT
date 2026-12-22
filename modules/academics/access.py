"""Who is who for a class: the teacher of a group, the coordinator of a programme, the office.

Marks, attendance, the timetable and electives all ask the same questions ("does this person teach this group?", "do they
coordinate this programme?"), so the answers live here once. Nothing in this file writes anything.

    from modules.academics import access

    access.teaches_group(user, group)        # assigned to the group as instructor, co-instructor or tutor
    access.instructs_group(user, group)      # assigned as instructor or co-instructor (not a tutor)
    access.coordinates_group(user, group)    # coordinator of a programme the group belongs to
    access.is_office_staff(user)             # holds the office staff role now (the Dean does not count)

A role counts only while its dates allow it: every check reads `user.has_role` and `user.scope_ids`, which honour them.
Only the teaching assignment decides who teaches a group, and only a current one: a teacher taken off a group (the assignment has an
end date that is not after today) has no rights on it from that moment. A name left on an old dated class never gives rights on it.
"""
from .models import TeachingAssignment, TeachingGroup, current_assignment_q

INSTRUCTOR_ROLES = ("instructor", "co_instructor")


def is_office_staff(user):
    """True for a signed-in person who holds the office staff role now. The Dean and the super admin are not office staff."""
    return bool(user and user.is_authenticated and user.has_role("office_staff"))


def coordinator_programmes(user):
    """The ids (as text) of the programmes this person coordinates now. Empty for everyone else."""
    if not user or not user.is_authenticated:
        return set()
    return {str(pid) for pid in user.scope_ids("programme_coordinator", "programme")}


# --- which programmes a group or an offering belongs to ------------------------------------------------

def programme_ids_of_group(group):
    """The programmes a teaching group belongs to, as a set of text ids.

    The offering's own programme when it has one. For a shared elective (no programme on the offering) it is every programme
    of the sections attached to the group and of the students placed in it one by one.
    """
    if group.offering.programme_id:
        return {str(group.offering.programme_id)}
    found = {str(pid) for pid in group.sections.values_list("batch__programme_id", flat=True)}
    found |= {str(pid) for pid in group.memberships.values_list("student__programme_id", flat=True)}
    return found


def programme_ids_of_offering(offering):
    """The programmes an offering belongs to: its own, or (shared electives) those of all its groups."""
    if offering.programme_id:
        return {str(offering.programme_id)}
    found = set()
    for group in offering.groups.all():
        found |= programme_ids_of_group(group)
    return found


def coordinates_group(user, group):
    """True when the person coordinates a programme the group belongs to."""
    return bool(coordinator_programmes(user) & programme_ids_of_group(group))


def coordinates_offering(user, offering):
    """True when the person coordinates a programme the offering belongs to."""
    return bool(coordinator_programmes(user) & programme_ids_of_offering(offering))


# --- teaching assignments ---------------------------------------------------------------------------------

def _assignments(user):
    if not user or not user.is_authenticated:
        return TeachingAssignment.objects.none()
    return TeachingAssignment.objects.current().filter(faculty__user=user)


def teaches_group(user, group):
    """True when the person is assigned to the group in any teaching role (instructor, co-instructor or tutor)."""
    return _assignments(user).filter(group=group).exists()


def instructs_group(user, group):
    """True when the person is the instructor or a co-instructor of the group. A tutor is not."""
    return _assignments(user).filter(group=group, role__in=INSTRUCTOR_ROLES).exists()


def teaches_offering(user, offering):
    """True when the person is assigned to at least one group of the offering, in any teaching role."""
    return _assignments(user).filter(group__offering=offering).exists()


def instructs_offering(user, offering):
    """True when the person is instructor or co-instructor of at least one group of the offering."""
    return _assignments(user).filter(group__offering=offering, role__in=INSTRUCTOR_ROLES).exists()


def groups_taught(user, offering):
    """The offering's groups the person is assigned to (any teaching role), as a queryset."""
    return TeachingGroup.objects.filter(current_assignment_q("assignments__"), offering=offering, assignments__faculty__user=user).distinct() \
        if user and user.is_authenticated else TeachingGroup.objects.none()


def groups_instructed(user, offering):
    """The offering's groups the person is instructor or co-instructor of, as a queryset."""
    return TeachingGroup.objects.filter(current_assignment_q("assignments__"), offering=offering, assignments__faculty__user=user,
                                        assignments__role__in=INSTRUCTOR_ROLES).distinct() if user and user.is_authenticated else TeachingGroup.objects.none()
