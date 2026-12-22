"""LOAD TEST ONLY: add many fictional students, faculty and office staff to a demo database, so a load test (scripts/load/locustfile.py) has
enough different people to sign in as.

    python manage.py seed_demo                                   # the demo data first
    python manage.py seed_load_users --students 1000 --faculty 60 --office 20

It refuses to run unless DEMO_MODE is on, like `seed_demo`, and it is for the separate load-test stack only:
every account it makes has the known demo password. Never run it on the production database.

What it makes, all fictional, all at the address `@load.fcb.example`:
  students     "Load Student 0001"...   each is a copy of a demo student: the same section, enrolments, elective choices, fee records, marks and
               attendance rows (about a hundred), so a page costs what a real student's page costs. The privacy notice is already acknowledged.
  faculty      "Load Faculty 001"...    each teaches two classes that already have registers and marks (a record, a role, two teaching assignments).
  office       "Load Office 01"...      the office staff role. Run the load stack with REQUIRE_TWO_STEP_FOR_STAFF=false, or they cannot sign in.
Run it again with larger numbers to add more: people that exist are left alone (the number is "how many in total"). Nothing is ever deleted.
Real faculty and staff of the department (the directory records) get no account: the load faculty are separate, made-up people.
"""
import uuid

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q

from core.demo import DEMO_PASSWORD
from core.models import Notification, Role, RoleAssignment, User

DOMAIN = "load.fcb.example"
CHUNK = 400  # people per transaction


def _clone(rows, field, new_student):
    """Unsaved copies of `rows` (a queryset of rows that point at a template student through `field`), now pointing at `new_student`."""
    copies = []
    for row in rows:
        row.pk = uuid.uuid4()
        row._state.adding = True
        setattr(row, field, new_student)
        copies.append(row)
    return copies


class Command(BaseCommand):
    help = "Load test only: add fictional students, faculty and office staff to a demo database (DEMO_MODE must be on)."

    def add_arguments(self, parser):
        parser.add_argument("--students", type=int, default=0, help="How many load students there should be in total.")
        parser.add_argument("--faculty", type=int, default=0, help="How many load faculty there should be in total.")
        parser.add_argument("--office", type=int, default=0, help="How many load office staff there should be in total.")

    def handle(self, *args, **options):
        if not settings.FCB.get("DEMO_MODE"):
            raise CommandError("DEMO_MODE is off. This command makes accounts with a known password and is for the load-test stack only.")
        self.password = make_password(DEMO_PASSWORD)  # hashed once: the same hash for every account, so making a thousand costs seconds, not minutes
        self.roles = {key: Role.objects.get(key=key) for key in ("student", "faculty", "office_staff")}
        self.notice = self._notice_version()
        made = {"students": self.students(options["students"]), "faculty": self.faculty(options["faculty"]), "office": self.office(options["office"])}
        self.stdout.write(self.style.SUCCESS(f"Load people added: {made['students']} students, {made['faculty']} faculty, {made['office']} office staff. "
                                             f"Password: {DEMO_PASSWORD}"))

    # --- shared ------------------------------------------------------------------------------------------------------

    def _notice_version(self):
        from modules.privacy.services import current_notice

        notice = current_notice()
        return notice.version if notice else ""

    def _missing(self, prefix, total, width):
        """The numbers 1..total that have no account yet."""
        have = set(User.objects.filter(email__startswith=prefix, email__endswith="@" + DOMAIN).values_list("email", flat=True))
        return [n for n in range(1, total + 1) if f"{prefix}{n:0{width}d}@{DOMAIN}" not in have]

    def _accounts(self, numbers, prefix, width, label, role_key):
        """Make the user rows (role, acknowledgement of the privacy notice and three notifications included). Returns the users in order."""
        from modules.privacy.models import ACKNOWLEDGED, ConsentRecord

        users = User.objects.bulk_create([
            User(email=f"{prefix}{n:0{width}d}@{DOMAIN}", first_name="Load", last_name=f"{label} {n:0{width}d}", password=self.password, is_active=True)
            for n in numbers])
        RoleAssignment.objects.bulk_create([RoleAssignment(user=user, role=self.roles[role_key]) for user in users])
        if self.notice:
            ConsentRecord.objects.bulk_create([ConsentRecord(user=user, purpose=ACKNOWLEDGED, notice_version=self.notice, how="page") for user in users])
        Notification.objects.bulk_create([Notification(user=user, title=f"Notice {k}", body="A notice for the load test.", kind="general")
                                          for user in users for k in range(3)])
        return users

    # --- students ----------------------------------------------------------------------------------------------------

    def students(self, total):
        from modules.academics.models import Enrollment, GroupMembership
        from modules.assessments.models import Mark
        from modules.attendance.models import AttendanceRecord
        from modules.electives.models import ElectiveAllocation
        from modules.fees.models import FeeRecord
        from modules.people.models import Student

        todo = self._missing("load.student", total, 4) if total else []
        if not todo:
            return 0
        templates = list(Student.objects.filter(user__isnull=False, status="active", section__isnull=False).exclude(email__endswith="@" + DOMAIN)
                         .annotate(rows=Count("attendance")).filter(rows__gt=0).order_by("email"))
        if not templates:
            raise CommandError("There is no demo student with attendance to copy. Run seed_demo first.")
        tables = [(Enrollment, "student"), (GroupMembership, "student"), (AttendanceRecord, "student"), (Mark, "student"),
                  (FeeRecord, "student"), (ElectiveAllocation, "student")]
        for start in range(0, len(todo), CHUNK):
            numbers = todo[start:start + CHUNK]
            with transaction.atomic():
                users = self._accounts(numbers, "load.student", 4, "Student", "student")
                students, template_of = [], {}
                for position, (n, user) in enumerate(zip(numbers, users)):
                    template = templates[(n - 1) % len(templates)]
                    student = Student(user=user, student_type_id=template.student_type_id, programme=template.programme, batch=template.batch,
                                      section=template.section, full_name=f"Load Student {n:04d}", email=user.email, status="active",
                                      joined_on=template.joined_on, classifier_confirmed=True)
                    students.append(student)
                    template_of[position] = template
                Student.objects.bulk_create(students)
                for model, field in tables:
                    copies = []
                    for position, student in enumerate(students):
                        copies += _clone(model.objects.filter(**{field: template_of[position]}), field, student)
                    model.objects.bulk_create(copies, batch_size=2000)
            self.stdout.write(f"  students: {start + len(numbers)} of {len(todo)}")
        return len(todo)

    # --- faculty -----------------------------------------------------------------------------------------------------

    def faculty(self, total):
        from modules.academics.models import TeachingAssignment, TeachingGroup
        from modules.people.models import Faculty

        todo = self._missing("load.faculty", total, 3) if total else []
        if not todo:
            return 0
        groups = list(TeachingGroup.objects.annotate(held=Count("sessions", filter=Q(sessions__attendance__isnull=False), distinct=True))
                      .filter(held__gt=0).order_by("-held", "pk")[:24])
        if not groups:
            raise CommandError("There is no class with a register to teach. Run seed_demo first.")
        with transaction.atomic():
            users = self._accounts(todo, "load.faculty", 3, "Faculty", "faculty")
            people = Faculty.objects.bulk_create([
                Faculty(user=user, title="Dr.", full_name=f"Load Faculty {n:03d}", slug=f"load-faculty-{n:03d}", designation="assistant_professor", is_public=False)
                for n, user in zip(todo, users)])
            TeachingAssignment.objects.bulk_create([
                TeachingAssignment(group=groups[(n * 2 + k) % len(groups)], faculty=person, role="instructor")
                for n, person in zip(todo, people) for k in range(2)])
        return len(todo)

    # --- office staff ------------------------------------------------------------------------------------------------

    def office(self, total):
        todo = self._missing("load.office", total, 2) if total else []
        if not todo:
            return 0
        with transaction.atomic():
            self._accounts(todo, "load.office", 2, "Office", "office_staff")
        return len(todo)
