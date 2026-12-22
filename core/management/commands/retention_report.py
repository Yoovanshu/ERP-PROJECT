"""Print which records are past their retention period today, per rule, with the account ids of the people. Changes nothing.

    python manage.py retention_report            show the review
    python manage.py retention_report --save     also record it as a dated review for the data protection officer (what the scheduled job does)

The periods are the schedule in core/retention.py, with any change from FCB_RETENTION in the settings. Nothing is anonymised or deleted.
"""
from django.core.management.base import BaseCommand

from core import retention


class Command(BaseCommand):
    help = "Show the records that are past their retention period (nothing is changed)."

    def add_arguments(self, parser):
        parser.add_argument("--save", action="store_true", help="Also record the review as a dated RetentionReview row.")

    def handle(self, *args, **options):
        for problem in retention.overrides_problems():
            self.stderr.write(f"Warning: {problem}")
        if options["save"]:
            row = retention.record_review()
            self.stdout.write(retention.report_text(row.results, row.reviewed_on))
            self.stdout.write(f"\nRecorded as a review of {row.reviewed_on:%d %B %Y}.")
        else:
            self.stdout.write(retention.report_text(retention.compute()))
