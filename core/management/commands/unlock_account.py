"""Lift the sign-in lock on one account (for the server team).

    python manage.py unlock_account --email someone@example.com

An account locks for 15 minutes after 10 wrong passwords, or after 5 wrong two-step codes. The person can wait, or choose a new
password (that also unlocks it), or you can run this. It lifts the lock on the account only, not on the visitor's address.
Writes an audit entry. Nothing is deleted.
"""
from django.core.management.base import BaseCommand

from core import signin_guard


class Command(BaseCommand):
    help = "Lift the sign-in lock on one account (wrong passwords or wrong two-step codes)."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True, help="The email the person signs in with.")

    def handle(self, *args, **options):
        email = signin_guard.normalise(options["email"])
        signin_guard.unlock_account(email)
        self.stdout.write(self.style.SUCCESS(f"Sign-in lock lifted for {signin_guard.mask_email(email)}."))
