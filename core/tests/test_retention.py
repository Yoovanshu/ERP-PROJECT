"""The retention schedule and the review (core/retention.py): proposals marked To confirm, a job that only LISTS what is past its period."""
import datetime
import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from core import retention
from core.models import AuditEvent, Notification, Offboarding, RetentionReview, User

# The real day, not a fixed date: the records below are made some days before the real clock (`timezone.now()`), so a fixed day here stops
# matching them after a few weeks. It was fixed at 18 October 2026, and one test began to fail in late November 2026.
TODAY = timezone.localdate()


def kinds(key):
    rule = retention.SCHEDULE[key]
    return rule.kind, rule.amount


def test_the_schedule_holds_the_proposed_periods_and_every_one_is_marked_to_confirm():
    assert kinds("academic_record") == ("permanent", 0)
    assert kinds("attendance") == ("years", 5) and "batch ends" in retention.SCHEDULE["attendance"].counted_from
    assert kinds("fees") == ("years", 8)
    assert kinds("grievance") == ("years", 5) and "closed" in retention.SCHEDULE["grievance"].counted_from
    assert kinds("research_ethics") == ("years", 10)
    assert kinds("profile_answers") == ("years", 1) and kinds("restricted_fields") == ("years", 1)
    assert kinds("contact_details") == ("days_after_off", 365) and kinds("account_security") == ("days_after_off", 365)
    assert kinds("notifications") == ("years", 2) and kinds("invitations") == ("years", 1)
    assert kinds("server_logs") == ("outside", 200)
    for rule in retention.SCHEDULE.values():
        assert rule.confirm and rule.legal_note and rule.description and chr(0x2014) not in rule.legal_note + rule.confirm, rule.key
    assert retention.SCHEDULE["contact_details"].period == "While the account is active, plus 365 days"
    assert retention.SCHEDULE["fees"].period == "8 years after the record was made"


def test_the_office_can_change_a_period_in_the_settings_and_a_typo_is_ignored_and_named(settings):
    settings.FCB_RETENTION = {"fees": {"years": 10}, "attendance": "permanent", "contact_details": {"days": 400}, "academic_record": {"years": 50}}
    changed = retention.rules()
    assert changed["fees"].amount == 10 and changed["attendance"].kind == "permanent" and changed["contact_details"].amount == 400
    assert changed["academic_record"].kind == "years" and changed["academic_record"].amount == 50
    assert retention.overrides_problems() == []
    settings.FCB_RETENTION = {"nope": {"years": 1}, "fees": {"days": 3}, "notifications": {"years": 0}, "invitations": "forever"}
    assert len(retention.overrides_problems()) == 4
    assert retention.rules()["fees"].amount == 8 and retention.rules()["notifications"].amount == 2  # the shipped periods stay


def old_notification(user, years):
    note = Notification.objects.create(user=user, title="Old", body="Text")
    Notification.objects.filter(pk=note.pk).update(created_at=timezone.now() - datetime.timedelta(days=365 * years + 5))
    return note


def test_records_older_than_their_period_are_listed_with_the_ids_of_the_people_and_nothing_else(student):
    old_notification(student.user, 3)
    Notification.objects.create(user=student.user, title="New", body="Text")
    results = retention.compute(TODAY)
    entry = results["notifications"]
    assert entry["people"] == [student.user.pk] and entry["by_model"]["core.Notification"] == 1 and entry["records"] == 1
    text = json.dumps(results)
    assert student.user.email not in text and student.full_name not in text


def test_a_longer_period_in_the_settings_takes_the_record_off_the_list(student, settings):
    old_notification(student.user, 3)
    settings.FCB_RETENTION = {"notifications": {"years": 5}}
    assert "notifications" not in retention.compute(TODAY)


def test_a_period_counted_from_the_end_of_the_batch_falls_due_after_the_whole_year(student):
    from modules.attendance.models import LeaveRequest

    LeaveRequest.objects.create(ref_no="LV-1", student=student, kind="medical", from_date=TODAY, to_date=TODAY, reason="Fever")
    end = student.batch.expected_end_year  # the batch ends in 2027; five years after that is the end of 2032
    assert "attendance" not in retention.compute(datetime.date(end + 5, 12, 31))
    due = retention.compute(datetime.date(end + 6, 1, 1))["attendance"]
    assert due["people"] == [student.user.pk] and due["by_model"]["attendance.LeaveRequest"] == 1


def test_a_period_counted_from_the_day_the_account_was_switched_off(student):
    user = student.user
    user.is_active = False
    user.save(update_fields=["is_active"])
    row = Offboarding.objects.create(user=user, reason="Course completed", leaving_on=TODAY, done_at=timezone.now() - datetime.timedelta(days=400))
    due = retention.compute(TODAY)["contact_details"]
    assert user.pk in due["people"] and due["by_model"]["people.Student"] == 1
    Offboarding.objects.filter(pk=row.pk).update(done_at=timezone.now() - datetime.timedelta(days=100))
    assert "contact_details" not in retention.compute(TODAY)  # off for 100 days only
    Offboarding.objects.filter(pk=row.pk).update(done_at=timezone.now() - datetime.timedelta(days=400), reactivated_at=timezone.now())
    user.is_active = True
    user.save(update_fields=["is_active"])
    assert "contact_details" not in retention.compute(TODAY)  # switched on again


def test_a_permanent_rule_and_an_active_account_never_list_anything(student):
    assert "academic_record" not in retention.compute(datetime.date(2100, 1, 1))
    assert "contact_details" not in retention.compute(datetime.date(2100, 1, 1))  # nobody was switched off


def test_the_job_records_one_review_and_changes_nothing(student, faculty):
    old_notification(student.user, 3)
    before = {u.pk: (u.email, u.first_name, u.is_active) for u in User.objects.all()}
    notes = Notification.objects.count()
    result = retention.retention_review(TODAY)
    assert "review recorded" in result and "nothing changed" in result
    review = RetentionReview.objects.get()
    assert review.reviewed_on == TODAY and review.total_records >= 1 and review.total_people >= 1
    assert review.results["notifications"]["people"] == [student.user.pk]
    assert review.schedule["fees"] == "8 years after the record was made"
    assert {u.pk: (u.email, u.first_name, u.is_active) for u in User.objects.all()} == before and Notification.objects.count() == notes
    assert not AuditEvent.objects.filter(action="anonymise").exists()
    event = AuditEvent.objects.get(action="retention_review")
    assert student.user.email not in json.dumps(event.changes) + event.summary


def test_the_job_does_not_write_a_new_review_every_five_minutes(student):
    retention.retention_review(TODAY)
    assert "not due yet" in retention.retention_review(TODAY + datetime.timedelta(days=29))
    assert RetentionReview.objects.count() == 1
    assert "review recorded" in retention.retention_review(TODAY + datetime.timedelta(days=30))
    assert RetentionReview.objects.count() == 2


def test_the_job_is_one_of_cores_scheduled_jobs_and_run_jobs_runs_it(db, roles):
    from core.modules import registry

    assert "retention_review" in [job.__name__ for job in registry.get("core").scheduled_jobs()]
    out = StringIO()
    call_command("run_jobs", stdout=out)
    assert "core.retention_review" in out.getvalue()
    assert RetentionReview.objects.count() == 1


def test_the_report_command_shows_the_review_and_saves_only_when_asked(student):
    old_notification(student.user, 3)
    out = StringIO()
    call_command("retention_report", stdout=out)
    text = out.getvalue()
    assert "Nothing has been changed" in text and "Portal notifications" in text and str(student.user.pk) in text
    assert student.user.email not in text and RetentionReview.objects.count() == 0
    call_command("retention_report", "--save", stdout=StringIO())
    assert RetentionReview.objects.count() == 1


def test_the_report_says_so_when_nothing_is_due(db, roles):
    out = StringIO()
    call_command("retention_report", stdout=out)
    assert "nothing is past its period" in out.getvalue()
