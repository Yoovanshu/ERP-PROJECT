"""Portal notices: office staff and the Dean send to any audience, teachers to the groups they teach, programme coordinators to their
programme; a notice made in the website editor is a public website notice with its author recorded."""
import datetime

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent, RoleAssignment
from modules.notices import services
from modules.notices.models import Notice, NoticeReceipt

COMPOSE = "/portal/notices/new/"


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dara")


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin", first_name="Asha")


@pytest.fixture
def coordinator(make_user, structure):
    return make_user("pc@test.example", "faculty", "programme_coordinator", first_name="Arjun",
                     scope={"programme_coordinator": ("programme", structure["programme"].pk)})


def post_notice(client, user, **audience):
    client.force_login(user)
    data = {"title": "Exam forms", "category": "examination", "summary": "Fill them in", "body": "Details", "requires_ack": ""}
    data.update(audience)
    return client.post(COMPOSE, data)


def made():
    return Notice.objects.filter(title="Exam forms").first()


# --- who may send what -------------------------------------------------------------------------------------------

def test_office_staff_and_the_dean_send_to_any_audience(office, dean, student, structure, client):
    for person in (office, dean):
        Notice.objects.all().delete()
        post_notice(client, person, programmes=[str(structure["programme"].pk)], roles=["faculty"], is_public="on", pinned="on")
        notice = made()
        assert notice.author == person and notice.is_public and notice.pinned
        assert notice.audience == {"programmes": [str(structure["programme"].pk)], "roles": ["faculty"]}


def test_a_teacher_sends_only_to_groups_they_teach_and_cannot_widen_it(faculty, structure, student, client):
    group = structure["group"]
    other = group.__class__.objects.create(offering=group.offering, label="Another group")  # taught by someone else
    post_notice(client, faculty.user, groups=[str(group.pk)], programmes=[str(structure["programme"].pk)], roles=["student"], is_public="on")
    notice = made()
    assert notice.audience == {"groups": [str(group.pk)]} and not notice.is_public
    Notice.objects.all().delete()
    post_notice(client, faculty.user, groups=[str(other.pk)])
    assert made() is None  # not one of their groups
    post_notice(client, faculty.user)
    assert made() is None  # no audience is not "everyone"


def test_a_programme_coordinator_sends_to_their_programme_only(coordinator, structure, student, client):
    post_notice(client, coordinator, programmes=[str(structure["programme"].pk)], roles=["faculty"], is_public="on")
    notice = made()
    assert notice.audience == {"programmes": [str(structure["programme"].pk)]} and not notice.is_public and notice.author == coordinator
    assert notice.delivered_at and NoticeReceipt.objects.filter(notice=notice, user=student.user).exists()  # sending delivers it


def test_a_coordinator_cannot_choose_another_programme_its_batches_or_nothing(coordinator, structure, student, client):
    Notice.objects.all().delete()
    post_notice(client, coordinator, programmes=[str(structure["mcom"].pk)])
    assert made() is None
    post_notice(client, coordinator, batches=[str(structure["mcom_batch"].pk)])
    assert made() is None
    post_notice(client, coordinator, sections=[str(structure["mcom_section"].pk)])
    assert made() is None
    post_notice(client, coordinator)
    assert made() is None
    post_notice(client, coordinator, batches=[str(structure["batch"].pk)])  # a batch of their own programme
    assert made().audience == {"batches": [str(structure["batch"].pk)]}


def test_the_compose_page_is_closed_to_everyone_else(student, make_user, admin, client):
    plain_teacher = make_user("plain@test.example", "faculty")  # teaches no group and coordinates nothing
    for person in (student.user, plain_teacher, admin):
        client.force_login(person)
        assert client.get(COMPOSE).status_code == 403, person
        assert client.post(COMPOSE, {"title": "Hello", "category": "general"}).status_code == 403
    assert made() is None


def test_the_office_pages_for_notices_are_not_for_the_super_admin_or_teachers(admin, faculty, office, client):
    notice = Notice.objects.create(title="Staff meeting", is_public=False, audience={})
    for person in (admin, faculty.user):
        client.force_login(person)
        assert client.get(reverse("notices:manage")).status_code == 403
        assert client.get(reverse("notices:stats", args=[notice.slug])).status_code == 403
    client.force_login(office)
    assert client.get(reverse("notices:manage")).status_code == 200


def test_a_role_that_has_ended_receives_no_notice(make_user, structure):
    current = make_user("current@test.example", "faculty")
    former = make_user("former@test.example", "faculty")
    RoleAssignment.objects.filter(user=former, role_id="faculty").update(valid_until=datetime.date.today() - datetime.timedelta(days=1))
    notice = Notice.objects.create(title="Staff", is_public=False, audience={"roles": ["faculty"]})
    assert services.deliver(notice) == 1
    assert NoticeReceipt.objects.filter(notice=notice, user=current).exists() and not NoticeReceipt.objects.filter(notice=notice, user=former).exists()


def test_acknowledging_a_notice_that_asks_for_nothing_is_a_message_not_an_error(student, client):
    notice = Notice.objects.create(title="FYI", is_public=True, audience={})
    client.force_login(student.user)
    response = client.post(reverse("notices:read", args=[notice.slug]), {"action": "ack"}, follow=True)
    assert response.status_code == 200 and "does not ask for an acknowledgement" in response.content.decode()


# --- the website editor -----------------------------------------------------------------------------------------

@pytest.fixture
def root(db):
    from wagtail.models import Collection, Locale, Page, Site

    Locale.objects.get_or_create(language_code="en")
    page = Page.add_root(title="Root", slug="root")
    Site.objects.create(hostname="testserver", root_page=page, is_default_site=True)
    Collection.add_root(name="Root")


@pytest.fixture
def editor(make_user):
    person = make_user("platform@test.example", "super_admin", first_name="Edith")
    person.is_superuser = True
    person.is_staff = True
    person.save()
    return person


BODY = ('{"blocks": [{"key": "a1", "text": "Closed on Friday.", "type": "unstyled", "depth": 0, "inlineStyleRanges": [], '
        '"entityRanges": []}], "entityMap": {}}')  # the rich text editor posts its content as JSON


def cms_notice(client, editor, **extra):
    client.force_login(editor)
    data = {"title": "Holiday", "slug": "holiday", "summary": "The department is closed", "body": BODY, "category": "general",
            "publish_at": timezone.now().strftime("%Y-%m-%d %H:%M"), "link_url": "", "link_label": ""}
    data.update(extra)
    return client.post("/cms/snippets/notices/notice/add/", data)


def test_a_notice_made_in_the_website_editor_records_the_editor_and_is_public_only(root, editor, client):
    response = cms_notice(client, editor, audience='{"roles": ["student"]}', is_public="", author="1")
    assert response.status_code == 302, getattr(response, "context", None) and response.context["form"].errors
    notice = Notice.objects.get(slug="holiday")
    assert notice.author == editor and notice.is_public and notice.audience == {} and notice.delivered_at is None


def test_delivery_of_a_website_notice_names_the_editor_in_the_audit_log_and_sends_to_no_inbox(root, editor, student, client):
    cms_notice(client, editor)
    notice = Notice.objects.get(slug="holiday")
    Notice.objects.filter(pk=notice.pk).update(publish_at=timezone.now() - datetime.timedelta(minutes=1))
    services.deliver_due()
    notice.refresh_from_db()
    assert notice.delivered_at and not NoticeReceipt.objects.filter(notice=notice).exists()
    event = AuditEvent.objects.get(object_type="notices.Notice", object_id=str(notice.pk), action="publish")
    assert event.actor == editor


def test_the_website_editor_neither_lists_nor_opens_a_portal_notice(root, editor, client):
    private = Notice.objects.create(title="Marks query for one student", slug="marks-query", is_public=False, audience={"users": [1]})
    public = Notice.objects.create(title="Public holiday", slug="public-holiday", is_public=True)
    client.force_login(editor)
    listing = client.get("/cms/snippets/notices/notice/").content.decode()
    assert "Public holiday" in listing and "Marks query" not in listing
    assert client.get(f"/cms/snippets/notices/notice/edit/{private.pk}/").status_code == 404
    assert client.get(f"/cms/snippets/notices/notice/edit/{public.pk}/").status_code == 200
