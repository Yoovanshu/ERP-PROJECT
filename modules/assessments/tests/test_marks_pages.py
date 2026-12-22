"""The marks pages as each role meets them: who is let in, who sees what, and that a refused POST changes nothing."""
import pytest
from django.urls import reverse

from modules.assessments import services
from modules.assessments.models import AssessmentComponent, Mark


@pytest.fixture
def offering(structure):
    return structure["offering"]


@pytest.fixture
def component(offering, cast):
    item = services.save_component(offering, cast.instructor.user, "Class test", 20, 100)
    services.save_grid(offering, cast.instructor.user, {(str(cast.student.pk), str(item.pk)): "17.5"})
    return item


def page(offering):
    return reverse("assessments:offering", args=[offering.pk])


def post_grid(client, offering, student, component, text="3"):
    return client.post(page(offering), {"action": "grid", f"m_{student.pk}_{component.pk}": text})


@pytest.mark.parametrize("who", ["instructor", "tutor", "other_teacher"])
def test_teachers_of_the_course_open_it(client, offering, cast, component, who):
    client.force_login(getattr(cast, who).user)
    assert client.get(page(offering)).status_code == 200


@pytest.mark.parametrize("who", ["coordinator", "office", "dean"])
def test_the_coordinator_the_office_and_the_dean_open_it(client, offering, cast, component, who):
    client.force_login(getattr(cast, who))
    assert client.get(page(offering)).status_code == 200


@pytest.mark.parametrize("who", ["admin", "outsider", "other_coordinator", "ended_coordinator"])
def test_the_super_admin_a_student_and_other_coordinators_are_refused(client, offering, cast, component, who):
    client.force_login(getattr(cast, who))
    assert client.get(page(offering)).status_code == 403


def test_a_teacher_with_no_group_in_the_course_is_refused(client, offering, cast, component, make_user):
    from modules.people.models import Faculty

    stranger = make_user("stranger-teacher@test.example", "faculty")
    Faculty.objects.create(user=stranger, full_name="Stray Teacher", designation="assistant_professor", is_public=False)
    client.force_login(stranger)
    assert client.get(page(offering)).status_code == 403


def test_the_office_sees_released_marks_only(client, offering, cast, component):
    client.force_login(cast.office)
    assert "17.5" not in client.get(page(offering)).content.decode()  # entered, not released
    services.release(component, cast.instructor.user)
    assert "17.5" in client.get(page(offering)).content.decode()


def test_the_dean_sees_released_marks_only(client, offering, cast, component):
    client.force_login(cast.dean)
    assert "17.5" not in client.get(page(offering)).content.decode()
    services.release(component, cast.instructor.user)
    assert "17.5" in client.get(page(offering)).content.decode()


def test_the_coordinator_reads_draft_marks_in_a_grid_that_cannot_be_edited(client, offering, cast, component):
    client.force_login(cast.coordinator)
    html = client.get(page(offering)).content.decode()
    assert "17.5" in html and "Save marks" not in html and "Lock marks" in html


@pytest.mark.parametrize("who", ["coordinator", "office", "dean", "admin", "other_teacher", "other_coordinator", "outsider"])
def test_a_refused_grid_post_changes_nothing(client, offering, cast, component, who):
    person = getattr(cast, who)
    client.force_login(getattr(person, "user", person))
    response = post_grid(client, offering, cast.student, component, "3")
    assert response.status_code in (302, 403)
    assert Mark.objects.get(student=cast.student, component=component).marks == 17.5


def test_a_teacher_grid_post_is_saved(client, offering, cast, component):
    client.force_login(cast.instructor.user)
    assert post_grid(client, offering, cast.student, component, "19").status_code == 302
    assert Mark.objects.get(student=cast.student, component=component).marks == 19


@pytest.mark.parametrize("who", ["office", "dean", "coordinator", "tutor"])
def test_a_refused_component_post_changes_nothing(client, offering, cast, component, who):
    person = getattr(cast, who)
    client.force_login(getattr(person, "user", person))
    response = client.post(page(offering), {"action": "component", "name": "Sneaky", "max_marks": "10", "weight": "0"})
    assert response.status_code == 403
    assert AssessmentComponent.objects.filter(offering=offering).count() == 1


@pytest.mark.parametrize("who", ["tutor", "office", "dean", "admin"])
def test_a_refused_release_post_releases_nothing(client, offering, cast, component, who):
    person = getattr(cast, who)
    client.force_login(getattr(person, "user", person))
    assert client.post(page(offering), {"action": "release", "component": str(component.pk)}).status_code == 403
    component.refresh_from_db()
    assert component.released_at is None


@pytest.mark.parametrize("who", ["instructor", "office", "dean", "other_coordinator"])
def test_a_refused_lock_post_locks_nothing(client, offering, cast, component, who):
    person = getattr(cast, who)
    client.force_login(getattr(person, "user", person))
    assert client.post(page(offering), {"action": "lock"}).status_code == 403
    assert not services.is_locked(offering)


def test_the_coordinator_locks_and_unlocks_through_the_page(client, offering, cast, component):
    client.force_login(cast.coordinator)
    assert client.post(page(offering), {"action": "lock", "note": "Done"}).status_code == 302
    assert services.is_locked(offering)
    assert client.post(page(offering), {"action": "unlock", "reason": "Typo"}).status_code == 302
    assert not services.is_locked(offering)
    assert "Typo" in client.get(page(offering)).content.decode()  # the lock history shows why


def test_the_excel_sheet_goes_to_office_staff_teachers_and_coordinators_but_not_the_dean(client, offering, cast, component):
    services.release(component, cast.instructor.user)
    for person, expected in ((cast.office, 200), (cast.coordinator, 200), (cast.instructor.user, 200), (cast.dean, 403), (cast.admin, 403)):
        client.force_login(person)
        assert client.get(page(offering) + "?export=1").status_code == expected


def test_the_list_pages_follow_the_same_rules(client, offering, cast, component):
    url = reverse("assessments:office")
    for person in (cast.office, cast.dean, cast.coordinator):
        client.force_login(person)
        assert client.get(url).status_code == 200
    for person in (cast.admin, cast.outsider, cast.instructor.user, cast.ended_coordinator):
        client.force_login(person)
        assert client.get(url).status_code == 403
    client.force_login(cast.other_coordinator)
    assert offering.course.code not in client.get(url).content.decode()  # another programme's coordinator sees none of this course


def test_a_student_sees_only_their_own_released_marks(client, offering, cast, component):
    client.force_login(cast.student.user)
    assert "17.5" not in client.get(reverse("assessments:mine")).content.decode()
    services.release(component, cast.instructor.user)
    assert "17.5" in client.get(reverse("assessments:mine")).content.decode()
    client.force_login(cast.student2.user)
    assert "17.5" not in client.get(reverse("assessments:mine")).content.decode()


def test_students_and_the_super_admin_are_refused_the_staff_marks_pages(client, offering, cast):
    for person in (cast.student.user, cast.admin):
        client.force_login(person)
        assert client.get(reverse("assessments:teaching")).status_code == 403
