"""When someone's sign-in email changes, the student, faculty or staff record linked to the account follows it."""
import pytest

from core import email_change, events
from core.models import AuditEvent, User
from core.tokens import email_change_tokens
from modules.people import handlers, services
from modules.people.models import Faculty, Staff, Student

NEW = "asha.new@elsewhere.example"


def confirm_a_change(person, dean, capture, new=NEW):
    """Run the whole story for `person`: asked by them, approved by `dean`, confirmed from the new address. The event handlers run."""
    change = email_change.request_change(person, new, requested_by=person)
    email_change.decide(dean, change, True)
    change.refresh_from_db()
    with capture(execute=True):
        email_change.confirm(change, email_change_tokens.make_token(change))
    return change


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dara")


def rows_about(record):
    return list(AuditEvent.objects.filter(object_type=record._meta.label, object_id=str(record.pk)).order_by("id"))


def test_the_handler_is_subscribed_to_the_event():
    assert handlers.keep_directory_email_in_step in events.handlers_for("account.email_changed")


def test_the_student_record_follows_the_new_sign_in_email(student, dean, django_capture_on_commit_callbacks):
    old = student.email
    confirm_a_change(student.user, dean, django_capture_on_commit_callbacks)
    student.refresh_from_db()
    assert student.user.email == NEW and student.email == NEW
    row = rows_about(student)[-1]
    assert row.action == "update" and row.actor == student.user
    assert row.changes == {"before": {"email": old}, "after": {"email": NEW}}
    assert "s***@test.example" in row.summary and "a***@elsewhere.example" in row.summary and NEW not in row.summary and old not in row.summary


def test_the_faculty_record_follows_the_new_sign_in_email(faculty, dean, django_capture_on_commit_callbacks):
    Faculty.objects.filter(pk=faculty.pk).update(email=faculty.user.email)
    confirm_a_change(faculty.user, dean, django_capture_on_commit_callbacks)
    faculty.refresh_from_db()
    assert faculty.email == NEW and rows_about(faculty)[-1].changes["after"] == {"email": NEW}


def test_the_staff_record_follows_the_new_sign_in_email(make_user, dean, django_capture_on_commit_callbacks):
    user = make_user("sunil@test.example", "office_staff", first_name="Sunil")
    record = Staff.objects.create(full_name="Sunil Rao", designation="Clerk", email=user.email, user=user)
    confirm_a_change(user, dean, django_capture_on_commit_callbacks)
    record.refresh_from_db()
    assert record.email == NEW and len(rows_about(record)) == 1


def test_an_address_typed_in_capitals_still_counts_as_the_old_address(student, dean, django_capture_on_commit_callbacks):
    Student.objects.filter(pk=student.pk).update(email=student.email.upper())
    confirm_a_change(student.user, dean, django_capture_on_commit_callbacks)
    student.refresh_from_db()
    assert student.email == NEW


def test_a_record_that_holds_some_other_address_is_left_alone(student, dean, django_capture_on_commit_callbacks):
    Student.objects.filter(pk=student.pk).update(email="parent@home.example")
    confirm_a_change(student.user, dean, django_capture_on_commit_callbacks)
    student.refresh_from_db()
    assert student.email == "parent@home.example" and rows_about(student) == []


def test_a_record_with_no_account_is_never_touched(student, dean, structure, django_capture_on_commit_callbacks):
    stranger = Student.objects.create(student_type_id="MBA", programme=structure["programme"], batch=structure["batch"], full_name="No Account",
                                      email=student.email, status="active")  # the same address, but not linked to any account
    confirm_a_change(student.user, dean, django_capture_on_commit_callbacks)
    stranger.refresh_from_db()
    assert stranger.email == "student@test.example"
    assert rows_about(stranger) == []


def test_running_it_twice_changes_nothing_the_second_time(student, dean, django_capture_on_commit_callbacks):
    confirm_a_change(student.user, dean, django_capture_on_commit_callbacks)
    assert services.follow_sign_in_email(student.user_id) == 0
    assert len(rows_about(student)) == 1


def test_a_change_that_was_approved_but_not_confirmed_changes_no_record(student, dean):
    change = email_change.request_change(student.user, NEW, requested_by=student.user)
    email_change.decide(dean, change, True)
    assert services.follow_sign_in_email(student.user_id) == 0
    student.refresh_from_db()
    assert student.email == "student@test.example" and rows_about(student) == []


def test_an_unknown_account_changes_nothing(db):
    assert services.follow_sign_in_email(987654) == 0


def test_the_account_is_never_changed_by_the_handler(student, dean, django_capture_on_commit_callbacks):
    confirm_a_change(student.user, dean, django_capture_on_commit_callbacks)
    assert User.objects.get(pk=student.user_id).email == NEW and User.objects.filter(email="student@test.example").count() == 0
