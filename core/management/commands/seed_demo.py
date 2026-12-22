"""Load reference data plus fictional demo people, classes, bookings and requests.

Never run this on the production database: it creates demo accounts with a
known password. Every demo email ends in @fcb.example.

    python manage.py seed_demo
    python manage.py seed_demo --only core academics people

On PostgreSQL (what a real server uses) it runs only when DEMO_MODE is on, which a laptop, the demo stack and the load-test stack say on purpose (production
settings refuse DEMO_MODE otherwise), or when you add --demo-database to say that this is a demo database. Even then it refuses a PostgreSQL database that
already holds accounts which are not demo accounts, so a real server's database is never given accounts with a known password.
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from core.modules import registry

DEMO_EMAIL_END = "@fcb.example"


def refusal(demo_mode, force, vendor, demo_database, real_accounts):
    """Why demo data must not be loaded here, or "" when it may be. Pure, so a test can say "PostgreSQL" without a PostgreSQL server.

    `demo_mode` DEMO_MODE; `force` the --force flag; `vendor` the database kind (connection.vendor); `demo_database` the --demo-database flag;
    `real_accounts` True when the database holds an account whose email does not end in @fcb.example."""
    if not demo_mode and not force:
        return "DEMO_MODE is off. This looks like production; demo accounts were not created."
    if vendor != "postgresql":
        return ""
    if not demo_mode and not demo_database:
        return ("This is a PostgreSQL database, which is what a real server uses, and DEMO_MODE is off. Demo accounts have a known password. "
                "If this is a throwaway demo database, add --demo-database. Nothing was created.")
    if not demo_mode and real_accounts:
        return "This PostgreSQL database already holds accounts that are not demo accounts, so it is not a demo database. Nothing was created."
    return ""


class Command(BaseCommand):
    help = "Load reference data and fictional demo data for trying the platform."

    def add_arguments(self, parser):
        parser.add_argument("--only", nargs="*", help="Module keys to seed (default: all enabled modules).")
        parser.add_argument("--force", action="store_true", help="Allow running when DEMO_MODE is off.")
        parser.add_argument("--demo-database", action="store_true", help="Say that this PostgreSQL database is a throwaway demo database (needed with --force when DEMO_MODE is off).")

    def handle(self, *args, **options):
        demo_mode = bool(settings.FCB.get("DEMO_MODE"))
        real_accounts = False
        if connection.vendor == "postgresql" and not demo_mode:
            from core.models import User

            real_accounts = User.objects.exclude(email__iendswith=DEMO_EMAIL_END).exists()
        problem = refusal(demo_mode, options["force"], connection.vendor, options["demo_database"], real_accounts)
        if problem:
            raise CommandError(problem)
        only = set(options["only"] or [])
        modules = [m for m in registry.in_dependency_order() if not only or m.key in only]
        # Reference data for every module first, so a module's demo data can rely on another
        # module's templates and settings (an ethics clearance needs the Service Desk letter template).
        for module in modules:
            with transaction.atomic():
                module.seed_reference()
        ctx = {}
        for module in modules:
            with transaction.atomic():
                result = module.seed_demo(ctx)
            self.stdout.write(f"  {module.key}: {result or 'nothing to add'}")
        self.stdout.write(self.style.SUCCESS("Demo data ready. Demo password: fcb-demo-2026"))
