"""Scheduled jobs of the website module (run by `python manage.py run_jobs`)."""
from . import editors


def sync_editor_group():
    """Make the members of the Wagtail group "Website editors" exactly the people who hold `website_editor` or `super_admin` today.

    `role.changed` keeps the group in step when a role is given or ended; this job catches a role that began or ended by its date.
    Returns "added N, removed M". Safe to run twice.
    """
    return editors.sync_all()
