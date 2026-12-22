"""Gives the Wagtail group "Website editors" the permission to add, change and view Videos.

Like `0004_brand_editor_permissions`: `editors.ensure_group` adds what is missing (here the permissions of the new `videoclip` snippet) and removes
nothing. Running it twice changes nothing. Nobody gets delete.
"""
from django.db import migrations

from modules.website import editors


def add_video_permissions(apps, schema_editor):
    editors.ensure_group(apps)


class Migration(migrations.Migration):

    dependencies = [
        ("website", "0005_media_slots"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("wagtailcore", "0094_alter_page_locale"),
        ("wagtailadmin", "0001_create_admin_access_permissions"),
        ("wagtailimages", "0027_image_description"),
        ("wagtaildocs", "0014_alter_document_file_size"),
    ]

    operations = [migrations.RunPython(add_video_permissions, migrations.RunPython.noop)]
