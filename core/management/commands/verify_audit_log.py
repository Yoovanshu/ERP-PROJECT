"""Check that the audit log has not been changed: recompute its hash chain and, if asked, compare it with saved anchors.

    python manage.py verify_audit_log
    python manage.py verify_audit_log --since-id 120000
    journalctl CONTAINER_NAME=fcb-digital-campus-jobs-1 --since "-200 days" -g FCB-AUDIT-ANCHOR -o cat --no-pager > anchors.txt
    python manage.py verify_audit_log --anchors anchors.txt
    journalctl ... | docker compose -f compose.prod.yaml exec -T web python manage.py verify_audit_log --anchors -

Prints "Audit log intact: N events, last hash X" and exits 0, or names the first broken link and exits 1. How the chain and the
"""
import sys
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core import audit_verify


class Command(BaseCommand):
    help = "Recompute the audit log's hash chain and report the first broken link (exit code 1), or confirm it is intact."

    def add_arguments(self, parser):
        parser.add_argument("--since-id", type=int, default=None, help="Start at this event id (the event before it is trusted).")
        parser.add_argument("--anchors", metavar="FILE", default=None,
                            help="A text file with FCB-AUDIT-ANCHOR lines taken from the server log, or - to read them from standard input. "
                                 "Each must still match the log.")

    def handle(self, *args, **options):
        result = audit_verify.verify_chain(since_id=options["since_id"])
        if not result.ok:
            raise CommandError(audit_verify.describe(result.problem))
        failures = []
        anchors = 0
        if options["anchors"]:
            source = options["anchors"]
            if source == "-":
                lines = sys.stdin.read().splitlines()
            else:
                path = Path(source)
                if not path.is_file():
                    raise CommandError(f"The anchors file {path} was not found.")
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            anchors = len(audit_verify.parse_anchors(lines))
            if not anchors:
                raise CommandError(f"No FCB-AUDIT-ANCHOR lines were found in {'the input' if source == '-' else source}.")
            failures = audit_verify.check_anchors(lines)
        if failures:
            raise CommandError("\n".join(failures))
        self.stdout.write(f"Audit log intact: {result.count} events, last hash {result.last_hash or '(none)'}")
        if anchors:
            self.stdout.write(f"All {anchors} saved anchors match the log.")
