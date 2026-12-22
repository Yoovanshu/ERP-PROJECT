"""Sign people out on every device (for the server team, and for incidents).

    python manage.py end_sessions --email someone@example.com      one person
    python manage.py end_sessions --all                            everyone

Everyone affected has to sign in again. Passwords, roles and data are not touched. Each run writes an audit entry
("Signed out everywhere"). Nothing is deleted.
"""
from django.core.management.base import BaseCommand, CommandError

from core import services, signin_guard
from core.models import User


class Command(BaseCommand):
    help = "Sign one person (--email) or everyone (--all) out on every device."

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--email", help="The email the person signs in with.")
        group.add_argument("--all", action="store_true", help="Sign everyone out (an incident).")

    def handle(self, *args, **options):
        if options["all"]:
            changed = services.end_every_session()
            self.stdout.write(self.style.SUCCESS(f"Signed out everywhere: {changed} accounts."))
            return
        email = signin_guard.normalise(options["email"])
        user = User.objects.filter(email=email).first()
        if user is None:
            raise CommandError("No account has that email.")
        services.end_all_sessions(user)
        self.stdout.write(self.style.SUCCESS(f"Signed out everywhere: {signin_guard.mask_email(email)}."))
