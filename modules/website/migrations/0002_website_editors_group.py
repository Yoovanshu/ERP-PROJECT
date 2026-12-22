"""Makes the Wagtail group "Website editors" and puts today's holders of `website_editor` and `super_admin` in it.

Wagtail checks Django permissions, not our roles, so without this group the role `website_editor` opens nothing in /cms/. The group
holds the admin, page permissions on the root page, image and document permissions on the root collection, and the public snippets
(see modules/website/editors.py). After this, `core.services.assign_role` and `end_role` keep the membership in step through the
event `role.changed`. Nothing is deleted, and running it twice changes nothing.
"""
from django.db import migrations

from modules.website import editors


def create_group_and_members(apps, schema_editor):
    editors.sync_all(apps)


class Migration(migrations.Migration):

    dependencies = [
        ("website", "0001_initial"),
        ("core", "0002_roles"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("wagtailcore", "0094_alter_page_locale"),
        ("wagtailadmin", "0001_create_admin_access_permissions"),
        ("wagtailimages", "0027_image_description"),
        ("wagtaildocs", "0014_alter_document_file_size"),
    ]

    operations = [
        # Nothing is undone on the way back: the group and its members are harmless, and a later sync would recreate them.
        migrations.RunPython(create_group_and_members, migrations.RunPython.noop),
    ]
