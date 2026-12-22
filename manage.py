#!/usr/bin/env python
"""Command-line entry point for FCB Digital Campus.

Common commands:
    python manage.py runserver            start the site on http://localhost:8000
    python manage.py migrate              create or update database tables
    python manage.py seed_demo            load department data plus demo accounts
    python manage.py startmodule <name>   scaffold a new feature module
"""
import os
import sys


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
