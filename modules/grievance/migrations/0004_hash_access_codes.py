"""Stores each grievance's access code as a salted hash, and hashes the codes already in the table.

The code is the secret that, with the ticket number, opens a grievance on the public tracking page. A copy of the database used to show every code. Now it
shows a hash (Django's password hasher, the same as for passwords) that cannot be typed on the page. Codes are compared without capitals, spaces or dashes, so they
are hashed the same way. A value that already looks like a hash (it contains "$") is left alone, so running it twice is safe. This cannot be turned back: the
original codes are gone from the database on purpose, and nobody can read them out of it, the maintainer included.
"""
from django.contrib.auth.hashers import make_password
from django.db import migrations, models


def hash_existing(apps, schema_editor):
    Grievance = apps.get_model("grievance", "Grievance")
    for pk, code in list(Grievance.objects.exclude(access_code="").values_list("pk", "access_code")):
        if "$" in code:
            continue
        Grievance.objects.filter(pk=pk).update(access_code=make_password("".join(code.split()).replace("-", "").upper()))


class Migration(migrations.Migration):

    dependencies = [
        ("grievance", "0003_roles"),
    ]

    operations = [
        migrations.AlterField(
            model_name="grievance",
            name="access_code",
            field=models.CharField(
                blank=True, max_length=128,
                help_text="A salted hash of the code that, with the ticket number, lets the person track it without signing in. The code itself is shown once."),
        ),
        migrations.RunPython(hash_existing),  # no way back: the original codes are not kept
    ]
