"""Gives the Wagtail group "Website editors" the permission to open and change the Brand and media settings.

The group already exists on a site that ran `0002_website_editors_group`; `editors.ensure_group` adds what is missing (here the
permissions of the new `brandsettings` setting) and removes nothing. Running it twice changes nothing.
"""
from django.db import migrations

from modules.website import editors


def add_brand_permissions(apps, schema_editor):
    editors.ensure_group(apps)


class Migration(migrations.Migration):

    dependencies = [
        ("website", "0003_brand_settings"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("wagtailcore", "0094_alter_page_locale"),
        ("wagtailadmin", "0001_create_admin_access_permissions"),
        ("wagtailimages", "0027_image_description"),
        ("wagtaildocs", "0014_alter_document_file_size"),
    ]

    operations = [migrations.RunPython(add_brand_permissions, migrations.RunPython.noop)]
