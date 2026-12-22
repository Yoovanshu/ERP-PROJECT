"""Installs the first privacy notice, "draft-1": the text of notice_draft.py, clearly marked as a draft awaiting the university's approval.

Safe to run twice (it does nothing when a version with this name exists). Reversing it does nothing: a published notice is never removed.
"""
import datetime

from django.db import migrations

from modules.privacy import notice_draft


def install(apps, schema_editor):
    Notice = apps.get_model("privacy", "PrivacyNotice")
    if Notice.objects.filter(version=notice_draft.VERSION).exists():
        return
    current = not Notice.objects.filter(is_current=True).exists()  # never take the place of a notice somebody already published
    Notice.objects.create(version=notice_draft.VERSION, title=notice_draft.TITLE, body=notice_draft.BODY, is_draft=True, is_current=current,
                          published_on=datetime.date(2026, 10, 18))


class Migration(migrations.Migration):
    dependencies = [("privacy", "0001_initial")]
    operations = [migrations.RunPython(install, migrations.RunPython.noop)]
