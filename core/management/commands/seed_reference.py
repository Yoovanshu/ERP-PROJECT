"""Load real department reference data (programmes, courses, faculty, staff).

Safe to run in production and safe to run twice: rows are matched by their
codes and updated, never duplicated.

    python manage.py seed_reference
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from core.modules import registry


class Command(BaseCommand):
    help = "Load real reference data from seed/ (programmes, courses, faculty, staff)."

    def handle(self, *args, **options):
        for module in registry.in_dependency_order():
            with transaction.atomic():
                result = module.seed_reference()
            if result:
                self.stdout.write(f"  {module.key}: {result}")
        self.stdout.write(self.style.SUCCESS("Reference data loaded."))
