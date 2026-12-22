"""A website editor corrects a programme's public text in /cms/ and nothing else, and cannot add a programme."""
import pytest
from django.contrib.auth.models import Group, Permission

from modules.website import editors

PUBLIC = {"summary": "A new two-sentence summary.", "highlights": '["Placements", "Analytics"]', "admission_route": "CUET", "admission_url": "https://example.com/apply",
          "syllabus_url": "https://example.com/syllabus", "contact_email": "office@example.com"}


@pytest.fixture
def editor(make_user, site):
    person = make_user("editor@test.example", "website_editor", first_name="Web")
    editors.sync_user(person.pk)
    return person


def edit_url(structure):
    return f"/cms/snippets/academics/programme/edit/{structure['programme'].pk}/"


def test_the_programme_form_offers_only_the_public_text(client, structure, editor):
    client.force_login(editor)
    response = client.get(edit_url(structure))
    assert response.status_code == 200
    for name in PUBLIC:
        assert f'name="{name}"'.encode() in response.content, name
    for name in ("code", "is_active", "level", "student_type", "has_timetable", "duration_terms", "colour", "order", "short_name", "name"):
        assert f'name="{name}"'.encode() not in response.content, name


def test_a_post_that_names_the_system_fields_changes_only_the_public_text(client, structure, editor):
    programme = structure["programme"]
    before = (programme.code, programme.level, programme.is_active, programme.has_timetable, programme.student_type_id, programme.short_name)
    client.force_login(editor)
    response = client.post(edit_url(structure), {**PUBLIC, "code": "renamed-by-editor", "level": "ug", "is_active": "", "has_timetable": "", "short_name": "Hijacked"})
    assert response.status_code in (200, 302)
    programme.refresh_from_db()
    assert programme.summary == PUBLIC["summary"] and programme.admission_route == "CUET"  # the legitimate edit works
    assert (programme.code, programme.level, programme.is_active, programme.has_timetable, programme.student_type_id, programme.short_name) == before


def test_the_editor_can_open_the_list_of_programmes_but_not_add_one(client, structure, editor):
    client.force_login(editor)
    assert client.get("/cms/snippets/academics/programme/").status_code == 200
    assert client.get("/cms/snippets/academics/programme/add/").status_code != 200


def test_the_editor_group_no_longer_holds_the_add_permission_even_when_it_was_given_before(db):
    group = editors.ensure_group()
    add = Permission.objects.get(content_type__app_label="academics", codename="add_programme")
    group.permissions.add(add)  # a site that ran the earlier version
    editors.ensure_group()
    names = set(Group.objects.get(name=editors.GROUP_NAME).permissions.values_list("codename", flat=True))
    assert "add_programme" not in names and {"change_programme", "view_programme"} <= names
    assert "add_notice" in names  # the other snippets keep their add permission
