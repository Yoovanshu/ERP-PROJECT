"""The committees this module needs, added as roles the office can give in Settings."""
from django.db import migrations

ROLES = [
    ("grievance_committee", "Grievance committee", "Sees and answers every grievance, including conduct complaints."),
    ("ethics_committee", "Research ethics committee", "Reviews research ethics applications and clears them."),
]


def create_roles(apps, schema_editor):
    Role = apps.get_model("core", "Role")
    for key, name, description in ROLES:
        Role.objects.update_or_create(key=key, defaults={"name": name, "description": description})


class Migration(migrations.Migration):
    dependencies = [("core", "0002_roles"), ("grievance", "0002_escalation")]
    operations = [migrations.RunPython(create_roles, migrations.RunPython.noop)]
