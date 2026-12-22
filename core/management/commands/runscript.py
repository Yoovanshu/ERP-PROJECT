"""Run a Python script inside Django: the same as `manage.py shell < script.py`, but it also works in Windows PowerShell.

    python manage.py runscript scripts/dev/smoke.py
    python manage.py runscript scripts/dev/gen_docs.py

PowerShell has no `<` redirection, so the older form does not work there. On a Mac or Linux both forms are fine.
A relative path is looked for from the folder you are in, then from the project folder.
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Run a Python script with Django ready (works on Windows, Mac and Linux)."

    def add_arguments(self, parser):
        parser.add_argument("script", help="Path of the .py file, for example scripts/dev/smoke.py")

    def handle(self, *args, **options):
        path = Path(options["script"]).expanduser()
        if not path.is_absolute() and not path.exists():
            path = Path(settings.BASE_DIR) / path
        if not path.is_file():
            raise CommandError(f"There is no script at {options['script']}")
        namespace = {"__name__": "__main__", "__file__": str(path)}
        # This command exists to run the file the person typed on the command line, as `python file.py` would.
        # It never takes code from a web request or the database.
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), namespace)  # nosec B102
