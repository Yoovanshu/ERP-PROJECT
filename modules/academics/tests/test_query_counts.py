"""Teacher names on a list of classes cost no query when the list loaded the current teachers with it (they cost one for every class before)."""
from core.tests.queries import count_queries
from modules.academics.models import TeachingAssignment, TeachingGroup, current_assignments_prefetch


def test_faculty_names_come_from_the_prefetch_and_only_current_teachers_are_listed(structure, faculty, make_user):
    from django.utils import timezone

    from modules.people.models import Faculty

    group = structure["group"]
    gone = Faculty.objects.create(user=make_user("gone@test.example", "faculty"), title="Dr.", full_name="Gone Away", designation="assistant_professor", is_public=False)
    TeachingAssignment.objects.create(group=group, faculty=gone, role="co_instructor", ended_on=timezone.localdate())
    listed = list(TeachingGroup.objects.filter(pk=group.pk).prefetch_related(current_assignments_prefetch()))
    names, queries = count_queries(lambda: [g.faculty_names() for g in listed])
    assert queries == 0 and names == [faculty.display_name] and "Gone" not in names[0]
    alone, queries = count_queries(lambda: TeachingGroup.objects.get(pk=group.pk).faculty_names())  # without the prefetch it asks, and answers the same
    assert queries == 2 and alone == names[0]  # the group, then its current teachers
