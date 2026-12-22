"""Graduates: told 14 days before, switched off after the grace period, never while a batch is active, never twice."""
import datetime

import pytest
from django.core import mail
from django.core.management import call_command
from django.utils import timezone

from core import lifecycle
from core.models import AuditEvent, Notification, Offboarding, RoleAssignment, User
from modules.academics import services as academics
from modules.academics.models import Batch, Section
from modules.people import graduates
from modules.people.models import Faculty, Student

TODAY = timezone.localdate()


def days(n, start=None):
    return (start or TODAY) + datetime.timedelta(days=n)


@pytest.fixture
def finished(structure, make_user, office):
    """Two students of a batch the office has just moved to alumni (so both are marked graduated today)."""
    batch = Batch.objects.create(programme=structure["programme"], label="2024-26", intake_year=2024, expected_end_year=2026)
    section = Section.objects.create(batch=batch, label="")
    people = []
    for n in range(2):
        user = make_user(f"grad{n}@students.example", "student", first_name=f"Grad{n}")
        people.append(Student.objects.create(user=user, student_type_id="MBA", programme=structure["programme"], batch=batch, section=section,
                                              full_name=f"Grad {n}", email=user.email, status="active"))
    assert academics.promote_batches(office, today=datetime.date(2026, 10, 18)) == [batch]
    for student in people:
        student.refresh_from_db()
        assert student.status == "graduated"
    return people


def user_of(student):
    return User.objects.get(pk=student.user_id)


# --- the timeline ---------------------------------------------------------------------------------------

def test_defaults_are_ninety_days_of_grace_and_fourteen_days_of_notice():
    assert (graduates.grace_days(), graduates.notice_days()) == (90, 14)


def test_nothing_happens_before_the_notice_date(finished):
    counts = graduates.run(today=days(75))
    assert counts["waiting"] == 2 and not counts["told"] and not counts["switched_off"]
    assert not mail.outbox and not Offboarding.objects.exists()


def test_graduates_are_told_fourteen_days_before_with_plain_words(finished):
    counts = graduates.run(today=days(76))
    assert counts["told"] == 2 and len(mail.outbox) == 2
    message = next(m for m in mail.outbox if m.to == [finished[0].email])
    body = message.body
    leaves = days(90)
    assert f"{leaves:%A}, {leaves.day} {leaves:%B %Y}" in message.subject
    assert "switched off on" in body and "cannot sign in" in body
    assert "not deleted" in body and "marks, attendance, letters and requests stay with the department" in body
    assert "Documents page" in body and "/portal/services/" in body
    row = Offboarding.objects.get(user=finished[0].user)
    assert row.state == "scheduled" and row.leaving_on == leaves and row.source == "graduation" and row.by is None
    assert user_of(finished[0]).is_active  # told, not yet switched off
    assert Notification.objects.filter(user=finished[0].user, title__startswith="Your account will be switched off").exists()


def test_a_graduate_is_told_once_however_often_the_job_runs(finished):
    graduates.run(today=days(76))
    graduates.run(today=days(76))
    graduates.run(today=days(80))
    assert len(mail.outbox) == 2 and Offboarding.objects.count() == 2


def test_the_account_is_switched_off_on_the_day_after_the_grace_period_and_not_before(finished):
    graduates.run(today=days(76))
    graduates.run(today=days(89))
    assert user_of(finished[0]).is_active
    counts = graduates.run(today=days(90))
    assert counts["switched_off"] == 2
    for student in finished:
        user = user_of(student)
        assert not user.is_active and not RoleAssignment.objects.filter(user=user, valid_until__isnull=True).exists()
        row = Offboarding.objects.get(user=user)
        assert row.state == "done" and row.roles_ended == ["student"]
        assert AuditEvent.objects.filter(object_id=str(user.pk), summary__startswith="Offboarded").count() == 1  # one audit row per person
    assert graduates.run(today=days(91))["switched_off"] == 0


def test_every_record_of_the_graduate_is_kept(finished):
    graduates.run(today=days(76))
    graduates.run(today=days(90))
    for student in finished:
        assert Student.objects.filter(pk=student.pk, user=student.user, status="graduated").exists()
        assert student.status_history.filter(to_status="graduated").exists()


def test_the_job_writes_a_summary_line_only_when_something_happened(finished):
    graduates.run(today=days(10))
    assert not AuditEvent.objects.filter(summary__startswith="Graduates:").exists()
    graduates.run(today=days(76))
    graduates.run(today=days(90))
    lines = [event.summary for event in AuditEvent.objects.filter(summary__startswith="Graduates:").order_by("at")]
    assert lines == ["Graduates: 2 told, 0 switched off, 0 waiting, 0 called off", "Graduates: 0 told, 2 switched off, 0 waiting, 0 called off"]


def test_a_batch_that_finished_long_ago_still_gets_the_full_notice(finished):
    for student in finished:
        student.status_history.update(created_at=timezone.now() - datetime.timedelta(days=200))
    counts = graduates.run(today=TODAY)
    assert counts["told"] == 2 and counts["switched_off"] == 0
    assert all(row.leaving_on == days(14) for row in Offboarding.objects.all())
    assert graduates.run(today=days(14))["switched_off"] == 2


def test_the_settings_change_the_timeline(finished, settings):
    settings.FCB = {**settings.FCB, "GRADUATE_GRACE_DAYS": 30, "OFFBOARD_NOTICE_DAYS": 7}
    assert graduates.run(today=days(22))["waiting"] == 2
    assert graduates.run(today=days(23))["told"] == 2
    assert all(row.leaving_on == days(30) for row in Offboarding.objects.all())
    assert graduates.run(today=days(30))["switched_off"] == 2


# --- who is never touched -------------------------------------------------------------------------------

def test_a_student_whose_batch_is_still_active_is_never_touched(student, structure, make_user):
    graduated_early = make_user("early@students.example", "student")
    Student.objects.create(user=graduated_early, student_type_id="MBA", programme=structure["programme"], batch=structure["batch"], full_name="Early Grad",
                           email=graduated_early.email, status="graduated")  # marked graduated, but the batch is still active
    counts = graduates.run(today=days(1000))
    assert not counts["told"] and not counts["switched_off"] and not Offboarding.objects.exists() and not mail.outbox
    assert User.objects.get(pk=student.user_id).is_active and User.objects.get(pk=graduated_early.pk).is_active


@pytest.mark.parametrize("status", ["on_leave", "withdrawn", "applicant"])
def test_a_student_on_leave_or_withdrawn_in_a_finished_batch_is_not_touched(finished, status):
    Student.objects.filter(pk=finished[0].pk).update(status=status)
    graduates.run(today=days(76))
    graduates.run(today=days(90))
    assert user_of(finished[0]).is_active and not Offboarding.objects.filter(user=finished[0].user).exists()
    assert not user_of(finished[1]).is_active  # the other graduate is switched off as usual


def test_a_graduate_who_is_also_a_teacher_or_holds_a_staff_role_is_not_touched(finished, make_user):
    Faculty.objects.create(full_name="Grad Zero", designation="guest", email="grad0@students.example", user=finished[0].user, is_public=False)
    RoleAssignment.objects.create(user=finished[1].user, role_id="office_staff")
    graduates.run(today=days(76))
    graduates.run(today=days(90))
    assert user_of(finished[0]).is_active and user_of(finished[1]).is_active and not Offboarding.objects.exists()


def test_a_student_who_gets_an_active_batch_again_after_the_notice_is_called_off(finished, structure):
    graduates.run(today=days(76))
    Student.objects.filter(pk=finished[0].pk).update(batch=structure["batch"], status="active")  # joined a new programme
    counts = graduates.run(today=days(90))
    assert counts["called_off"] == 1 and counts["switched_off"] == 1
    assert user_of(finished[0]).is_active
    row = Offboarding.objects.get(user=finished[0].user)
    assert row.state == "cancelled" and "no longer qualifies" in row.note
    assert graduates.run(today=days(120))["told"] == 0


def test_someone_switched_on_again_or_called_off_is_not_switched_off_by_the_job_again(finished, office):
    graduates.run(today=days(76))
    graduates.run(today=days(90))
    lifecycle.reactivate(user_of(finished[0]), office, "Needs the account for a certificate")
    mail.outbox.clear()
    counts = graduates.run(today=days(400))
    assert not counts["told"] and not counts["switched_off"] and not mail.outbox
    assert user_of(finished[0]).is_active


def test_a_graduate_whose_scheduled_leaving_the_office_called_off_is_left_alone(finished, office):
    graduates.run(today=days(76))
    row = Offboarding.objects.get(user=finished[0].user)
    lifecycle.cancel_scheduled(row, office, note="Still needs the account")
    graduates.run(today=days(90))
    assert user_of(finished[0]).is_active and not user_of(finished[1]).is_active


def test_a_student_with_no_account_is_ignored(finished):
    Student.objects.create(student_type_id="MBA", programme=finished[0].programme, batch=finished[0].batch, full_name="No Account", status="graduated")
    assert graduates.run(today=days(76))["told"] == 2


# --- the scheduled job ----------------------------------------------------------------------------------

def test_run_jobs_runs_the_graduate_job(finished, capsys):
    call_command("run_jobs")
    assert "people.run_job: 0 told, 0 switched off, 2 waiting" in capsys.readouterr().out
