"""Fee tracking rules: publishing, payment details, checking, reminders and exam forms."""
import datetime
from decimal import Decimal

import pytest
from django.utils import timezone

from modules.fees import selectors, services
from modules.fees.models import ExamRegistration, ExamSession, FeeHead, FeeRecord, FeeSchedule


@pytest.fixture
def schedule(structure, student):
    head = FeeHead.objects.create(name="Programme fee", kind="programme")
    return FeeSchedule.objects.create(fee_head=head, label="Semester III fee", programme=structure["programme"], batch=structure["batch"],
                                      term=structure["term"], amount=Decimal("50000"), due_on=timezone.localdate() + datetime.timedelta(days=10))


def test_publish_covers_the_batch_once(schedule, student, structure, make_user):
    from modules.people.models import Student

    other = Student.objects.create(user=make_user("mcom@test.example", "student"), student_type_id="MCOM", programme=structure["mcom"],
                                   batch=structure["mcom_batch"], section=structure["mcom_section"], full_name="Ira Sen", status="active")
    assert services.publish(schedule, notify_students=False) == 1
    assert FeeRecord.objects.filter(schedule=schedule, student=student).exists()
    assert not FeeRecord.objects.filter(student=other).exists()
    assert services.publish(schedule, notify_students=False) == 0  # running again adds nobody twice


def test_payment_check_and_send_back(schedule, student, office):
    services.publish(schedule, notify_students=False)
    record = FeeRecord.objects.get(student=student)
    services.record_payment(record, Decimal("50000"), timezone.localdate(), " DU1234567890 ", user=student.user)
    record.refresh_from_db()
    assert record.status == "submitted" and record.txn_ref == "DU1234567890"
    with pytest.raises(services.FeeProblem):
        services.record_payment(record, Decimal("1"), timezone.localdate(), "again", user=student.user)
    with pytest.raises(services.FeeProblem):
        services.reject(record, office, "  ")
    services.reject(record, office, "Reference not found in the statement.")
    assert FeeRecord.objects.get(pk=record.pk).status == "rejected"
    services.record_payment(record, Decimal("50000"), timezone.localdate(), "DU999", user=student.user)  # may send again
    with pytest.raises(services.FeeProblem):  # no receipt was sent, so marking it paid needs a written reason
        services.verify(record, office)
    services.verify(record, office, "Seen on the University statement")
    record.refresh_from_db()
    assert record.status == "verified" and record.verified_by == office
    assert selectors.schedule_summary(schedule)["pct"] == 100


def test_future_dates_and_overdue(schedule, student):
    services.publish(schedule, notify_students=False)
    record = FeeRecord.objects.get(student=student)
    with pytest.raises(services.FeeProblem):
        services.record_payment(record, Decimal("50000"), timezone.localdate() + datetime.timedelta(days=1), "DU1")
    FeeSchedule.objects.filter(pk=schedule.pk).update(due_on=timezone.localdate() - datetime.timedelta(days=3))
    record.refresh_from_db()
    assert record.is_overdue and record.state == "overdue"
    assert selectors.schedule_summary(record.schedule)["overdue"] == 1


def test_reminders_go_once_a_day_to_unpaid_only(schedule, student, office):
    services.publish(schedule, notify_students=False)
    assert services.remind(schedule, office) == 1
    with pytest.raises(services.FeeProblem):
        services.remind(schedule, office)
    FeeSchedule.objects.filter(pk=schedule.pk).update(last_reminded_at=timezone.now() - datetime.timedelta(days=1))
    schedule.refresh_from_db()
    FeeRecord.objects.filter(student=student).update(status="verified")
    assert services.remind(schedule, office) == 0


def test_exam_session_rows_and_ticks(structure, student, office):
    session = ExamSession.objects.create(term=structure["term"], label="November-December 2026")
    assert services.open_session(session, office) == 1
    reg = ExamRegistration.objects.get(session=session, student=student)
    services.set_exam_flag(reg, "form_submitted", True, student.user)
    reg.refresh_from_db()
    assert reg.form_submitted and reg.form_submitted_at
    with pytest.raises(services.FeeProblem):
        services.set_exam_flag(reg, "is_staff", True, student.user)
    assert selectors.session_summary(session)["forms_pct"] == 100


def test_students_only_reach_their_own_fees(schedule, student, make_user, client):
    services.publish(schedule, notify_students=False)
    record = FeeRecord.objects.get(student=student)
    intruder = make_user("intruder@test.example", "student")
    from modules.people.models import Student

    Student.objects.create(user=intruder, student_type_id="MBA", programme=schedule.programme, batch=schedule.batch,
                           full_name="Other Person", status="active")
    client.force_login(intruder)
    response = client.post(f"/portal/fees/{record.pk}/pay/", {"amount": "1", "paid_on": "2026-01-01", "txn_ref": "x"})
    assert response.status_code == 404
    assert FeeRecord.objects.get(pk=record.pk).status == "pending"
