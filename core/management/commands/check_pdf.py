"""Check that this computer can make PDFs (letters, ID cards). Prints one line and exits 0 if it can, 1 if it cannot.

    python manage.py check_pdf

PDFs are made by WeasyPrint, which needs the Pango and GTK libraries. A Mac needs `brew install pango`; a Windows computer needs them next to the
 Everything else in the system works without them, and a letter
whose approval cannot be turned into a PDF just waits (the office presses Issue once this check passes).
"""
from django.core.management.base import BaseCommand, CommandError

from modules.services.services import PdfEngineMissing, pdf_bytes

SAMPLE = '<html><body style="font-family: sans-serif"><h1>FCB-ERP</h1><p>The PDF engine works.</p></body></html>'


class Command(BaseCommand):
    help = "Check that this computer can make PDFs. Exit code 0 if it can, 1 if it cannot."

    def handle(self, *args, **options):
        try:
            data = pdf_bytes(SAMPLE)
        except PdfEngineMissing as error:
            raise CommandError(str(error)) from error
        if data[:4] != b"%PDF":
            raise CommandError("The PDF engine started but did not make a PDF.")
        self.stdout.write(self.style.SUCCESS(f"The PDF engine works ({len(data)} bytes)."))
