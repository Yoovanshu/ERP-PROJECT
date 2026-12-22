"""Count the students under 18, for the data protection officer's quarterly report.

    python manage.py minors_report            the numbers only
    python manage.py minors_report --names    also each student's name, programme and the day they turn 18

It changes nothing. The expected number is zero or very few: the department's programmes are postgraduate.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from modules.people.rules import turns_18_on
from modules.privacy import minors


class Command(BaseCommand):
    help = "Count the students whose date of birth says they are under 18. Changes nothing."

    def add_arguments(self, parser):
        parser.add_argument("--names", action="store_true", help="Also list each student (name, programme, the day they turn 18). No contact details.")

    def handle(self, *args, **options):
        today = timezone.localdate()
        counts = minors.counts(today)
        self.stdout.write(f"Students under 18 on {today:%d %B %Y}: {counts['total']} ({counts['with_guardian_consent']} with a guardian's consent in force). Nothing was changed.")
        if options["names"]:
            for student in minors.students(today):
                self.stdout.write(f"  {student.full_name}, {student.programme.short_name} {student.batch.label}, turns 18 on {turns_18_on(student.date_of_birth):%d %B %Y}")
