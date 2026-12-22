"""The office fees overview costs the same number of queries for 2 schedules or 12 (it used to ask twice for every schedule)."""
import datetime
from decimal import Decimal

from django.utils import timezone

from core.tests.queries import same_for_any_size
from modules.fees import selectors
from modules.fees.models import FeeHead, FeeRecord, FeeSchedule


def test_the_term_overview_makes_the_same_queries_for_few_and_many_schedules(structure, student):
    head = FeeHead.objects.create(name="Programme fee", kind="programme")
    made = []

    def more_schedules(count):
        for _ in range(count):
            number = len(made) + 1
            schedule = FeeSchedule.objects.create(fee_head=head, label=f"Fee {number}", programme=structure["programme"], batch=structure["batch"], term=structure["term"],
                                                  amount=Decimal("1000"), due_on=timezone.localdate() - datetime.timedelta(days=number % 3))
            FeeRecord.objects.create(student=student, schedule=schedule, status="verified" if number % 2 else "pending", amount_paid=Decimal("1000") if number % 2 else None)
            made.append(schedule)

    few, many = same_for_any_size(more_schedules, lambda: selectors.term_overview(structure["term"]), small=2, large=10)
    assert few == many and many <= 5


def test_the_bulk_overview_gives_the_same_numbers_as_a_schedule_asked_alone(structure, student, make_user):
    head = FeeHead.objects.create(name="Programme fee", kind="programme")
    second = make_user("second@test.example", "student")
    from modules.people.models import Student

    other = Student.objects.create(user=second, student_type_id="MBA", programme=structure["programme"], batch=structure["batch"], section=structure["section"],
                                   full_name="Bela Das", status="active", classifier_confirmed=True)
    schedules = []
    for number, due in enumerate((-3, 5)):
        schedule = FeeSchedule.objects.create(fee_head=head, label=f"Fee {number}", programme=structure["programme"], batch=structure["batch"], term=structure["term"],
                                              amount=Decimal("2000"), due_on=timezone.localdate() + datetime.timedelta(days=due))
        FeeRecord.objects.create(student=student, schedule=schedule, status="verified", amount_paid=Decimal("2000"))
        FeeRecord.objects.create(student=other, schedule=schedule, status="pending")
        schedules.append(schedule)
    overview = selectors.term_overview(structure["term"])
    by_label = {row["schedule"].label: row for row in overview["rows"]}
    for schedule in schedules:
        alone = selectors.schedule_summary(schedule)
        row = by_label[schedule.label]
        assert {k: row[k] for k in row if k != "schedule"} == {k: alone[k] for k in alone if k != "schedule"}
    assert by_label["Fee 0"]["overdue"] == 1 and by_label["Fee 1"]["pending"] == 1  # the same pending record is late in one schedule and not yet due in the other
    assert overview["collected"] == Decimal("4000") and overview["pct"] == 50 and overview["proofs"] == 0 and overview["overdue_students"] == 1
