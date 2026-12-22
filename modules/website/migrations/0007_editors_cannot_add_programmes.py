"""Takes the permission to add a programme away from the Wagtail group "Website editors".

An editor corrects a programme's public text but must not make a programme: `editors.ensure_group` now leaves "add programme" out and removes it from a group
that already holds it. It removes nothing else and changes nothing the second time it runs. Nobody gets delete.
"""
from django.db import migrations

from modules.website import editors


def take_back_add_programme(apps, schema_editor):
    editors.ensure_group(apps)


class Migration(migrations.Migration):

    dependencies = [
        ("website", "0006_video_editor_permissions"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("wagtailcore", "0094_alter_page_locale"),
        ("wagtailadmin", "0001_create_admin_access_permissions"),
        ("wagtailimages", "0027_image_description"),
        ("wagtaildocs", "0014_alter_document_file_size"),
    ]

    operations = [migrations.RunPython(take_back_add_programme, migrations.RunPython.noop)]
