"""Create the fixed list of roles. Names can be edited later; keys cannot."""
from django.db import migrations

ROLES = [
    ("student", "Student", "Own profile, timetable, attendance, requests, electives, marks and notices."),
    ("office_bearer", "Office bearer", "A student who can request halls and events for a student body."),
    ("class_rep", "Class representative", "Relays notices and raises class-level requests."),
    ("faculty", "Faculty", "Own classes, rosters, attendance, marks, reschedules and hall bookings."),
    ("programme_coordinator", "Programme coordinator", "Approvals, electives, timetable drafts and reports for one programme."),
    ("phd_coordinator", "PhD coordinator", "Doctoral milestones, DRC schedules and PhD notices."),
    ("faculty_advisor", "Faculty advisor", "First approver of a student body's hall and event requests."),
    ("office_staff", "Office staff", "Student master, verification, requests, documents, fees, notices and bookings."),
    ("dean", "Dean", "Final approver where configured; every report."),
    ("website_editor", "Website editor", "Edits public pages, notices, events and news."),
    ("super_admin", "Super admin", "Settings, roles, modules and the audit log."),
]


def create_roles(apps, schema_editor):
    Role = apps.get_model("core", "Role")
    for key, name, description in ROLES:
        Role.objects.update_or_create(key=key, defaults={"name": name, "description": description})


class Migration(migrations.Migration):
    dependencies = [("core", "0001_initial")]
    operations = [migrations.RunPython(create_roles, migrations.RunPython.noop)]
