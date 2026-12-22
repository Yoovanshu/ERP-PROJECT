"""Print, or save as a plain-text sheet, the demo sign-ins: at least two accounts for each kind of user, with the password.

    python manage.py demo_logins                          print the sheet
    python manage.py demo_logins --file "<folder>/FCB-ERP Logins.txt"    save it (an existing file is kept, renamed, never overwritten)

The list comes from core/demo.py, so it always matches the accounts `seed_demo` creates. These are practice accounts for
fictional people; they exist only in demo mode and must never be used on a real server.
"""
import textwrap
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.demo import DEMO_PASSWORD, PERSONAS
from core.models import User

KINDS = [
    ("Student", "the student portal: timetable, subjects, attendance, marks, electives, fees, documents, grievances"),
    ("Faculty", "the faculty portal: classes, registers, marks, approvals"),
    ("Office staff", "the office portal: every queue, fees, notices, grievances, halls, reports"),
    ("Dean and admin", "the Dean opens the office portal and gives the last approval; the admin opens the admin portal: accounts, roles, modules and the audit log"),
]


def sheet(existing):
    """The text of the sheet. `existing` is the set of persona e-mails that exist in the database."""
    lines = [
        "FCB-ERP: demo sign-ins",
        "======================",
        "",
        "These are practice accounts for made-up people. They work only while the system runs in demo mode: `bash scripts/start.sh`",
        "runs that way; on Windows tick \"Start with practice data\" in the installer. Never use them, or this password, on a real server.",
        "",
        "HOW TO SIGN IN",
        "  1. Start FCB-ERP. Mac: double-click the FCB-ERP app. Windows: double-click FCB-ERP in the Start menu.",
        "     Your browser opens the site.",
        "  2. Go to the sign-in page: the site's address followed by /accounts/login/ . On a Mac the address is usually",
        "     http://127.0.0.1:8000 and on Windows http://127.0.0.1:8765 (your browser shows the real one).",
        "  3. Type the email and the password below.",
        "     Shortcut: the sign-in page also shows a card for each demo person. Click a card to sign in at once.",
        "  4. To try a second kind of user, click the round circle with your initials at the top right, choose Sign out,",
        "     then sign in as someone else.",
        "     To use two people at the same time, open one of them in a private window.",
        "",
        f"PASSWORD FOR EVERY ACCOUNT BELOW:   {DEMO_PASSWORD}",
        "",
    ]
    for kind, portal in KINDS:
        people = [p for p in PERSONAS if p.get("kind") == kind]
        lines += [kind.upper(), f"  ({portal})", ""]
        for number, person in enumerate(people, start=1):
            missing = "" if person["email"] in existing else "   [not created yet: run  python manage.py seed_demo]"
            lines.append(f"  {number}. Email:   {person['email']}{missing}")
            lines.append(f"     Who:     {person['name']}, {person['role']}")
            lines += [f"              {line}" for line in textwrap.wrap(person["blurb"], width=66)]
            lines.append("")
    lines += [
        "GOOD TO KNOW",
        "  - A person can hold several roles. For example coordinator@fcb.example is a teacher, the programme coordinator for",
        "    MBA (BA) and a member of the grievance committee, so it shows more menus than faculty@fcb.example.",
        "  - dpo@fcb.example is a teacher who is also the data protection officer. Her sidebar has Requests about data (under Data protection):",
        "    the queue of people's rights requests, the erasure plan and the button that anonymises a person. She has no general access to student records.",
        "  - admin@fcb.example is the platform admin: accounts, roles, modules (Settings, Modules), the audit log and the website editor at /cms/.",
        "    It cannot read private records and cannot open the office pages. Only the Dean changes approval chains.",
        "  - About 120 other practice students exist (the email ends @students.fcb.example). Nobody knows their passwords, on",
        "    purpose, so they only appear in lists. Real accounts are made by the office: Settings, People and roles, Invite someone.",
        "  - If a sign-in does not work, run  bash scripts/setup.sh  inside the Project-Files folder and try again.",
        "",
    ]
    return "\n".join(lines)


class Command(BaseCommand):
    help = "Print or save the demo sign-ins (at least two accounts for each kind of user) with the password."

    def add_arguments(self, parser):
        parser.add_argument("--file", help="Save the sheet as a text file here (an existing file is renamed first, never overwritten).")

    def handle(self, *args, **options):
        existing = set(User.objects.filter(email__in=[p["email"] for p in PERSONAS]).values_list("email", flat=True))
        text = sheet(existing)
        target = options.get("file")
        if not target:
            self.stdout.write(text)
            return
        path = Path(target).expanduser()
        if not path.parent.is_dir():
            raise CommandError(f"The folder does not exist: {path.parent}")
        if path.exists():
            kept = path.with_name(f"{path.stem} (earlier {timezone.localtime():%Y-%m-%d-%H%M}){path.suffix}")
            path.rename(kept)
            self.stdout.write(f"The earlier file was kept as {kept.name}")
        path.write_text(text, encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"Saved {path}"))
