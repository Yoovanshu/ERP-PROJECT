"""Faculty and staff records: the office never takes over or relinks a teacher's login."""
import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core.models import AuditEvent, RoleAssignment, User
from modules.people import services
from modules.people.forms import FacultyForm, StaffForm
from modules.people.models import Faculty, Staff


@pytest.fixture
def record(db):
    """A faculty record with an email and no sign-in account yet."""
    return Faculty.objects.create(title="Dr.", full_name="Nisha Verma", designation="assistant_professor", email="nisha@university.example", is_public=False)


def link_events(person):
    return list(AuditEvent.objects.filter(object_type="people.Faculty", object_id=str(person.pk)).order_by("at"))


# --- the email of a linked record is read-only ---------------------------------------------------------------

def test_the_email_of_a_record_with_an_account_cannot_be_changed(cast):
    form = FacultyForm({"title": "Dr.", "full_name": "Meera Test", "designation": "assistant_professor", "email": "someone-else@example.org", "sort_order": 100}, instance=cast.instructor)
    help_text = form.fields["email"].help_text
    assert form.fields["email"].disabled and "ask for an email change" in help_text and "My account" in help_text and "Settings, People and roles" in help_text
    assert "not built" not in help_text and "Dean or the platform admin approves" in help_text
    assert form.is_valid() and form.cleaned_data["email"] == cast.instructor.email  # what the browser sent is ignored
    form.save()
    cast.instructor.refresh_from_db()
    assert cast.instructor.email != "someone-else@example.org"


def test_the_email_of_a_record_with_no_account_can_still_be_corrected(record):
    form = FacultyForm({"title": "Dr.", "full_name": "Nisha Verma", "designation": "assistant_professor", "email": "nisha.verma@university.example", "sort_order": 100}, instance=record)
    assert not form.fields["email"].disabled and form.is_valid()
    assert form.save().email == "nisha.verma@university.example"


def test_the_staff_email_is_locked_in_the_same_way(make_user):
    person = Staff.objects.create(full_name="Sunil Rao", designation="Clerk", email="sunil@university.example", user=make_user("sunil@university.example", "office_staff"))
    form = StaffForm({"title": "", "full_name": "Sunil Rao", "designation": "Clerk", "employment": "regular", "email": "other@example.org", "sort_order": 100}, instance=person)
    assert form.fields["email"].disabled and form.is_valid() and form.save().email == "sunil@university.example"


def test_an_office_save_through_the_page_cannot_change_a_linked_email(client, cast):
    client.force_login(cast.office)
    url = reverse("people:faculty_edit", args=[cast.instructor.pk])
    response = client.post(url, {"title": "Dr.", "full_name": "Meera Test", "designation": "assistant_professor", "email": "takeover@example.org", "sort_order": 100})
    assert response.status_code == 302
    cast.instructor.refresh_from_db()
    assert cast.instructor.email != "takeover@example.org" and cast.instructor.user.email == "faculty@test.example"


# --- linking a record to an account -------------------------------------------------------------------------------

def test_an_invite_creates_the_account_gives_the_faculty_role_and_audits_the_link(record, cast):
    user, created = services.link_faculty_account(record, cast.office)
    record.refresh_from_db()
    assert created and record.user == user and user.email == "nisha@university.example" and user.has_role("faculty")
    event = link_events(record)[-1]
    assert event.actor == cast.office and event.changes == {"before": {"account": ""}, "after": {"account": "nisha@university.example", "account_created": True}}
    assert any("nisha@university.example" in m.to for m in mail.outbox)
    role_event = AuditEvent.objects.filter(object_type="core.RoleAssignment", actor=cast.office).latest("at")
    assert role_event.changes["after"]["role"] == "faculty"


def test_the_dean_can_invite_too(record, cast):
    assert services.link_faculty_account(record, cast.dean)[0].has_role("faculty")


@pytest.mark.parametrize("who", ["coordinator", "instructor", "admin", "outsider", "ended_coordinator"])
def test_nobody_else_invites(record, cast, who):
    person = getattr(cast, who)
    with pytest.raises(PermissionDenied):
        services.link_faculty_account(record, getattr(person, "user", person))
    record.refresh_from_db()
    assert record.user is None and not User.objects.filter(email="nisha@university.example").exists()


def test_a_record_that_already_has_an_account_is_never_relinked(cast, make_user):
    other = make_user("new-owner@university.example", "student")
    cast.instructor.email = "new-owner@university.example"  # someone points the record at another mailbox
    cast.instructor.save(update_fields=["email"])
    with pytest.raises(services.LinkProblem, match="already has a sign-in account"):
        services.link_faculty_account(cast.instructor, cast.office)
    cast.instructor.refresh_from_db()
    assert cast.instructor.user.email == "faculty@test.example" and not other.has_role("faculty")


def test_an_invite_needs_an_email(cast):
    person = Faculty.objects.create(title="Dr.", full_name="No Email", designation="guest", is_public=False)
    with pytest.raises(services.LinkProblem, match="email"):
        services.link_faculty_account(person, cast.office)


def test_a_free_existing_account_is_linked_without_a_new_invite(record, cast, make_user):
    existing = make_user("nisha@university.example", "student")
    existing.set_password("already-chosen-1")
    existing.save()
    user, created = services.link_faculty_account(record, cast.office)
    assert user == existing and not created and existing.has_role("student", "faculty")
    assert mail.outbox == []  # the person already has a password: no welcome link


def test_an_existing_account_is_refused_when_it_is_linked_to_another_record(record, cast, make_user):
    taken = make_user("nisha@university.example", "faculty")
    Faculty.objects.create(title="Dr.", full_name="Other Person", designation="guest", user=taken, is_public=False)
    with pytest.raises(services.LinkProblem, match="already linked to a faculty record"):
        services.link_faculty_account(record, cast.office)
    record.refresh_from_db()
    assert record.user is None


def test_an_existing_account_is_refused_when_it_is_linked_to_a_staff_record(record, cast, make_user):
    taken = make_user("nisha@university.example", "student")
    Staff.objects.create(full_name="Clerk", designation="Clerk", user=taken)
    with pytest.raises(services.LinkProblem, match="staff record"):
        services.link_faculty_account(record, cast.office)


@pytest.mark.parametrize("role", ["programme_coordinator", "phd_coordinator", "grievance_committee", "ethics_committee", "website_editor",
                                  "office_staff", "dean", "super_admin"])
def test_an_account_with_a_sensitive_or_privileged_role_is_never_linked_from_here(record, cast, make_user, role):
    scope = {role: ("programme", cast.structure["programme"].pk)} if role == "programme_coordinator" else None
    make_user("nisha@university.example", role, scope=scope)
    with pytest.raises(services.LinkProblem, match="staff role"):
        services.link_faculty_account(record, cast.office)
    record.refresh_from_db()
    assert record.user is None


def test_a_superuser_account_is_never_linked(record, cast):
    User.objects.create_superuser(email="nisha@university.example", password="x-long-password-1")
    with pytest.raises(services.LinkProblem, match="staff role"):
        services.link_faculty_account(record, cast.office)


def test_a_switched_off_account_is_never_linked(record, cast, make_user):
    off = make_user("nisha@university.example", "student")
    off.is_active = False
    off.save()
    with pytest.raises(services.LinkProblem, match="switched off"):
        services.link_faculty_account(record, cast.office)


def test_nobody_links_their_own_account(cast):
    own = Faculty.objects.create(title="Mr.", full_name="Neha Self", designation="guest", email=cast.office.email, is_public=False)
    with pytest.raises(services.LinkProblem, match="your own account"):
        services.link_faculty_account(own, cast.office)
    assert not RoleAssignment.objects.filter(user=cast.office, role_id="faculty").exists()


def test_a_role_that_ended_does_not_block_a_link_but_a_current_one_does(record, cast, make_user):
    import datetime

    from django.utils import timezone

    person = make_user("nisha@university.example", "student")
    RoleAssignment.objects.create(user=person, role_id="dean", valid_until=timezone.localdate() - datetime.timedelta(days=1))
    person.clear_role_cache()
    assert services.link_faculty_account(record, cast.office)[0] == person


# --- the pages ------------------------------------------------------------------------------------------------

def test_the_invite_through_the_page(client, record, cast):
    client.force_login(cast.office)
    url = reverse("people:faculty_edit", args=[record.pk])
    assert client.post(url, {"action": "invite"}).status_code == 302
    record.refresh_from_db()
    assert record.user and record.user.email == "nisha@university.example"
    assert client.post(url, {"action": "invite"}).status_code == 302  # a second click is a message, not a second account
    assert User.objects.filter(email="nisha@university.example").count() == 1


def test_a_refused_invite_through_the_page_is_a_message_and_links_nothing(client, record, cast, make_user):
    make_user("nisha@university.example", "dean")
    client.force_login(cast.office)
    response = client.post(reverse("people:faculty_edit", args=[record.pk]), {"action": "invite"}, follow=True)
    assert "staff role" in response.content.decode()
    record.refresh_from_db()
    assert record.user is None


def test_the_dean_reads_a_faculty_record_and_invites_but_cannot_edit_it(client, record, cast):
    client.force_login(cast.dean)
    url = reverse("people:faculty_edit", args=[record.pk])
    html = client.get(url).content.decode()
    assert "Create account and invite" in html and 'type="submit">Save<' not in html
    assert client.post(url, {"title": "Dr.", "full_name": "Changed Name", "designation": "guest", "sort_order": 1}).status_code == 403
    record.refresh_from_db()
    assert record.full_name == "Nisha Verma"


@pytest.mark.parametrize("who", ["coordinator", "admin", "outsider", "instructor"])
def test_other_roles_are_refused_the_faculty_pages(client, record, cast, who):
    person = getattr(cast, who)
    client.force_login(getattr(person, "user", person))
    assert client.get(reverse("people:faculty")).status_code == 403
    assert client.get(reverse("people:faculty_edit", args=[record.pk])).status_code == 403
    assert client.post(reverse("people:faculty_edit", args=[record.pk]), {"action": "invite"}).status_code == 403
    assert client.get(reverse("people:staff_new")).status_code == 403


def test_a_faculty_edit_is_audited_with_before_and_after_and_staff_edits_too(client, cast):
    client.force_login(cast.office)
    client.post(reverse("people:faculty_edit", args=[cast.instructor.pk]), {"title": "Dr.", "full_name": "Meera Test", "designation": "professor", "sort_order": 100})
    event = link_events(cast.instructor)[-1]
    assert event.changes["before"]["designation"] == "assistant_professor" and event.changes["after"]["designation"] == "professor"
    client.post(reverse("people:staff_new"), {"title": "", "full_name": "New Clerk", "designation": "Clerk", "employment": "regular", "sort_order": 100})
    staff = Staff.objects.get(full_name="New Clerk")
    assert AuditEvent.objects.filter(object_type="people.Staff", object_id=str(staff.pk)).latest("at").changes["before"] is None


def test_the_dean_reads_staff_records_and_cannot_add_one(client, cast):
    client.force_login(cast.dean)
    assert client.get(reverse("people:faculty")).status_code == 200
    assert client.post(reverse("people:staff_new"), {"full_name": "Fake Clerk", "designation": "Clerk", "employment": "regular", "sort_order": 100}).status_code == 403
    assert not Staff.objects.filter(full_name="Fake Clerk").exists()
