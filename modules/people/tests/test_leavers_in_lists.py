"""A switched-off account is not offered anywhere people are picked or listed for an action: teacher pickers, supervisor lists, the public
directory, role holders (who are told things and who approve)."""
import pytest
from django.urls import reverse

from core import lifecycle, roles
from modules.academics import services as academics
from modules.people.models import Faculty


@pytest.fixture
def leaver(cast, office):
    """A teacher with an account who has been offboarded, and a public record so the directory would list them."""
    person = cast.other_teacher
    person.is_public = True
    person.save(update_fields=["is_public"])
    lifecycle.offboard(person.user, office, "Left the department")
    return person


def test_roles_are_not_held_by_a_leaver_so_nobody_is_told_or_asked(cast, leaver):
    assert leaver.user not in roles.holders("faculty") and cast.instructor.user in roles.holders("faculty")


def test_the_teacher_picker_does_not_offer_a_leaver(client, cast, leaver):
    client.force_login(cast.office)
    html = client.get(reverse("academics:offerings")).content.decode()
    assert leaver.display_name not in html and cast.instructor.display_name in html


def test_a_leaver_cannot_be_given_a_class_by_the_page_or_the_service(client, cast, leaver):
    client.force_login(cast.office)
    response = client.post(reverse("academics:offerings"), {"action": "assign", "group": str(cast.group.pk), "faculty": str(leaver.pk)})
    assert response.status_code == 404
    with pytest.raises(ValueError, match="switched off"):
        academics.assign_teacher(cast.group, leaver, cast.office)
    assert academics.assign_teacher(cast.group, cast.instructor, cast.office)  # a teacher with a live account still can be


def test_a_leaver_is_not_listed_on_the_public_directory_or_in_search(client, cast, leaver):
    assert leaver.full_name not in client.get(reverse("people:directory")).content.decode()
    assert client.get(reverse("people:profile", args=[leaver.slug])).status_code == 200  # the page itself is a record, not a list
    from modules.people.module import PeopleModule

    assert not [hit for hit in PeopleModule().public_search(leaver.full_name.split()[0]) if hit.title == leaver.display_name]


def test_the_ethics_supervisor_list_does_not_offer_a_leaver(cast, leaver):
    from modules.grievance.forms import EthicsForm

    queryset = EthicsForm().fields["supervisor"].queryset
    assert leaver not in queryset and cast.instructor in queryset


def test_the_office_list_still_shows_a_leaver_with_a_clear_mark(client, cast, leaver):
    client.force_login(cast.office)
    html = client.get(reverse("people:faculty")).content.decode()
    assert leaver.display_name in html and "Switched off" in html
    assert Faculty.objects.filter(pk=leaver.pk).exists()
