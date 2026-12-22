"""The role "website editor" really opens the website editor (/cms/): Wagtail checks Django permissions, so the role is mirrored in the
Wagtail group "Website editors", and the membership follows the role (given, ended, expired, super admin)."""
import datetime

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from wagtail.models import Collection, GroupCollectionPermission, GroupPagePermission, Page

from core import services
from core.models import RoleAssignment
from modules.website import editors
from modules.website.jobs import sync_editor_group


@pytest.fixture
def root(db):
    """Wagtail's root page and root collection, which a database built without migrations does not have."""
    from wagtail.models import Locale, Site

    Locale.objects.get_or_create(language_code="en")
    page = Page.add_root(title="Root", slug="root")
    Site.objects.create(hostname="testserver", root_page=page, is_default_site=True)
    return {"page": page, "collection": Collection.add_root(name="Root")}


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin", first_name="Asha")


@pytest.fixture
def group(db):
    return editors.ensure_group()


def members():
    group = Group.objects.filter(name=editors.GROUP_NAME).first()
    return set(group.user_set.values_list("email", flat=True)) if group else set()


def grant(person, role, by, capture):
    with capture(execute=True):
        return services.assign_role(person, role, by=by)


def revoke(row, by, capture):
    with capture(execute=True):
        services.end_role(row, by=by)


def test_granting_the_role_puts_the_person_in_the_group_and_ending_it_takes_them_out(make_user, admin, django_capture_on_commit_callbacks):
    person = make_user("editor@test.example", "faculty")
    row = grant(person, "website_editor", admin, django_capture_on_commit_callbacks)
    assert members() == {"editor@test.example"}
    assert person.groups.filter(name=editors.GROUP_NAME).exists()
    revoke(row, admin, django_capture_on_commit_callbacks)
    assert members() == set()


def test_the_super_admin_role_follows_the_same_way(make_user, admin, django_capture_on_commit_callbacks):
    person = make_user("second@test.example", "faculty")
    row = grant(person, "super_admin", admin, django_capture_on_commit_callbacks)
    assert "second@test.example" in members()
    revoke(row, admin, django_capture_on_commit_callbacks)
    assert "second@test.example" not in members()


def test_holding_two_editor_roles_and_ending_one_keeps_the_person_in_the_group(make_user, admin, django_capture_on_commit_callbacks):
    person = make_user("both@test.example", "website_editor")
    grant(person, "super_admin", admin, django_capture_on_commit_callbacks)
    revoke(person.role_assignments.get(role_id="website_editor"), admin, django_capture_on_commit_callbacks)
    assert "both@test.example" in members()


def test_other_roles_do_not_join_the_group(make_user, admin, django_capture_on_commit_callbacks):
    for index, role in enumerate(["faculty", "office_staff", "dean", "phd_coordinator"]):
        grant(make_user(f"p{index}@test.example"), role, admin, django_capture_on_commit_callbacks)
    assert members() == set()


def test_the_group_exists_with_the_permissions_an_editor_needs_and_none_more(group, root):
    editors.ensure_group()
    names = {p.codename for p in group.permissions.all()}
    assert "access_admin" in names
    assert {"add_journalissue", "change_journalissue", "add_sitesettings", "change_sitesettings", "change_notice", "change_faculty"} <= names
    assert not {n for n in names if n.startswith("delete_")}
    assert not names & {"add_user", "change_user", "change_group", "add_group", "change_permission"}
    pages = set(GroupPagePermission.objects.filter(group=group, page=root["page"]).values_list("permission__codename", flat=True))
    assert pages == {"add_page", "change_page", "publish_page", "lock_page", "unlock_page"}
    collections = set(GroupCollectionPermission.objects.filter(group=group, collection=root["collection"]).values_list("permission__codename", flat=True))
    assert collections == {"add_image", "change_image", "choose_image", "add_document", "change_document", "choose_document"}


def test_making_the_group_twice_changes_nothing(group, root):
    editors.ensure_group()
    editors.ensure_group()
    assert GroupPagePermission.objects.filter(group=group).count() == 5
    assert GroupCollectionPermission.objects.filter(group=group).count() == 6
    assert Group.objects.filter(name=editors.GROUP_NAME).count() == 1


def test_the_editor_opens_the_website_editor_and_loses_it_when_the_role_ends(client, root, make_user, admin, django_capture_on_commit_callbacks):
    person = make_user("editor@test.example", "faculty")
    client.force_login(person)
    assert client.get("/cms/").status_code == 403
    row = grant(person, "website_editor", admin, django_capture_on_commit_callbacks)
    person = type(person).objects.get(pk=person.pk)  # a fresh object, like the next request
    assert person.has_perm("wagtailadmin.access_admin")
    assert client.get("/cms/").status_code == 200
    revoke(row, admin, django_capture_on_commit_callbacks)
    assert client.get("/cms/").status_code == 403
    assert not type(person).objects.get(pk=person.pk).has_perm("wagtailadmin.access_admin")


def test_the_editor_cannot_manage_accounts_or_groups_in_wagtail(client, root, make_user, admin, django_capture_on_commit_callbacks):
    person = make_user("editor@test.example", "faculty")
    grant(person, "website_editor", admin, django_capture_on_commit_callbacks)
    client.force_login(person)
    for url in ["/cms/users/", "/cms/groups/", "/cms/groups/new/"]:
        assert client.get(url).status_code != 200, url


def test_the_editor_form_for_faculty_has_no_account_link_and_the_notice_form_no_audience(client, root, make_user, admin, django_capture_on_commit_callbacks):
    person = make_user("editor@test.example", "faculty")
    grant(person, "website_editor", admin, django_capture_on_commit_callbacks)
    client.force_login(person)
    faculty_form = client.get("/cms/snippets/people/faculty/add/")
    assert faculty_form.status_code == 200
    assert b'name="full_name"' in faculty_form.content
    for field in (b'name="user"', b'name="is_dean"', b'name="email"'):
        assert field not in faculty_form.content
    notice_form = client.get("/cms/snippets/notices/notice/add/")
    assert notice_form.status_code == 200 and b'name="title"' in notice_form.content
    for field in (b'name="audience"', b'name="is_public"', b'name="author"', b'name="delivered_at"'):
        assert field not in notice_form.content


def test_a_role_that_expired_by_date_is_refused_at_once_and_removed_by_the_job(client, root, make_user, admin, django_capture_on_commit_callbacks):
    person = make_user("lapsed@test.example", "faculty")
    row = grant(person, "website_editor", admin, django_capture_on_commit_callbacks)
    RoleAssignment.objects.filter(pk=row.pk).update(valid_until=timezone.localdate() - datetime.timedelta(days=1))
    client.force_login(type(person).objects.get(pk=person.pk))
    assert client.get("/cms/").status_code == 403  # core/security.py checks the role itself on every request
    assert "lapsed@test.example" in members()  # still in the group until the next sync
    assert sync_editor_group().endswith("removed 1")  # the admin who made the grant joins at the same time: its own event had not run
    assert members() == {"admin@test.example"}


def test_a_role_that_starts_later_joins_when_it_starts(make_user, db):
    person = make_user("later@test.example", "faculty")
    row = RoleAssignment.objects.create(user=person, role_id="website_editor", valid_from=timezone.localdate() + datetime.timedelta(days=2))
    assert sync_editor_group() == "added 0, removed 0"
    RoleAssignment.objects.filter(pk=row.pk).update(valid_from=timezone.localdate())
    assert sync_editor_group() == "added 1, removed 0"
    assert members() == {"later@test.example"}
    assert sync_editor_group() == "added 0, removed 0"


def test_the_job_also_adds_existing_holders_like_the_data_migration_does(make_user, db):
    make_user("old-editor@test.example", "website_editor")
    make_user("old-admin@test.example", "super_admin")
    make_user("nobody@test.example", "faculty")
    assert sync_editor_group() == "added 2, removed 0"
    assert members() == {"old-editor@test.example", "old-admin@test.example"}


def test_a_person_added_by_hand_who_holds_no_editor_role_is_removed_by_the_next_sync(make_user, group):
    person = make_user("hand@test.example", "faculty")
    person.groups.add(group)
    editors.sync_user(person.pk)
    assert members() == set()


def test_the_events_are_listed_for_core():
    from core.modules import registry

    assert "role.changed" in registry.get("core").events_emitted()


def test_the_editor_cannot_change_the_email_of_a_linked_teacher_or_of_staff(client, root, make_user, admin, faculty, django_capture_on_commit_callbacks):
    """Office staff keep directory emails in the portal, where the email of a record linked to an account is read-only (nobody takes over a
    login by editing it). The website editor has no email field at all, and a crafted post from it leaves the email as it was."""
    from modules.people.models import Faculty, Staff

    editor = make_user("editor@test.example", "faculty")
    grant(editor, "website_editor", admin, django_capture_on_commit_callbacks)
    client.force_login(editor)
    teacher = Faculty.objects.get(pk=faculty.pk)
    teacher.email = "meera@fcb.example"
    teacher.save()
    page = client.get(f"/cms/snippets/people/faculty/edit/{teacher.pk}/")
    assert page.status_code == 200 and b'name="email"' not in page.content and b'name="full_name"' in page.content
    client.post(f"/cms/snippets/people/faculty/edit/{teacher.pk}/", {"title": "Dr.", "full_name": "Meera Test", "slug": teacher.slug, "designation": teacher.designation,
                                                                      "sort_order": 100, "email": "attacker@example.org", "is_public": "on"})
    assert Faculty.objects.get(pk=teacher.pk).email == "meera@fcb.example"
    clerk = Staff.objects.create(full_name="Clerk Test", designation="Clerk", email="clerk@fcb.example")
    page = client.get(f"/cms/snippets/people/staff/edit/{clerk.pk}/")
    assert page.status_code == 200 and b'name="email"' not in page.content and b'name="full_name"' in page.content
