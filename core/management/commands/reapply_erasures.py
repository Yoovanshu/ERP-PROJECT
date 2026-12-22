"""Anonymise again the people in the erasure ledger who are not anonymised in this database (run after restoring a backup).

    python manage.py reapply_erasures                 read the ledger and anonymise whoever is missing
    python manage.py reapply_erasures --dry-run       say who would be anonymised, change nothing
    python manage.py reapply_erasures --record-existing   add a ledger line for everyone already anonymised here who is not in it yet
    python manage.py reapply_erasures --ledger FILE   read another ledger file

Why: a restored backup brings back a person who was anonymised after the backup was made. The ledger (core/erasure_ledger.py) is a file outside
the database and outside the backups that holds one line per anonymised person, so their erasure is not lost. This is a system action: it
re-applies decisions the data protection officer already made, so no officer is asked, and every person it anonymises is audited. It is safe to
run twice. It refuses to run, and changes nothing, if any line of the ledger is malformed.
"""
from django.core.management.base import BaseCommand, CommandError

from core import erasure_ledger


class Command(BaseCommand):
    help = "Anonymise again the people in the erasure ledger who are not anonymised in this database (after a restore)."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Say who would be anonymised and change nothing.")
        parser.add_argument("--record-existing", action="store_true", help="Add a ledger line for each person already anonymised here but missing from the ledger.")
        parser.add_argument("--ledger", help="Read this ledger file instead of the one in the settings.")

    def handle(self, *args, **options):
        path = options["ledger"]
        if erasure_ledger.ledger_path() is None and not path:
            raise CommandError("No erasure ledger is set up (ERASURE_LEDGER_PATH is empty), so there is nothing to re-apply.")
        try:
            if options["record_existing"]:
                added = erasure_ledger.record_existing(path)
                self.stdout.write(f"Ledger lines added for people anonymised before the ledger existed: {added}")
                return
            result = erasure_ledger.reapply(dry_run=options["dry_run"], path=path)
        except erasure_ledger.LedgerError as error:
            raise CommandError(f"The ledger was not read, and nothing was changed. {error}") from error
        verb = "Would anonymise" if result["dry_run"] else "Anonymised again"
        self.stdout.write(f"Ledger: {result['lines']} lines, {result['people']} people.")
        self.stdout.write(f"{verb}: {len(result['reapplied'])}" + (f" (accounts {', '.join(map(str, result['reapplied']))})" if result["reapplied"] else ""))
        self.stdout.write(f"Already anonymised: {result['already']}")
        if result["missing"]:
            self.stdout.write(f"Not in this database (made after the backup, or another database): {len(result['missing'])}")
        if result["other_person"]:
            self.stdout.write(f"Left alone, the number now belongs to a different account (made after a restore): {len(result['other_person'])}"
                              f" (accounts {', '.join(map(str, result['other_person']))})")
        if result["blocked"]:
            for user_id, problem in result["blocked"]:
                self.stderr.write(f"Account {user_id} could not be anonymised: {problem}")
            raise CommandError(f"{len(result['blocked'])} people could not be anonymised. Fix the cause and run this again.")
