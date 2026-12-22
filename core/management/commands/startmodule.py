"""Create a new feature module with the standard folder layout.

    python manage.py startmodule library

creates modules/library/ with module.py, models.py, services.py, views.py,
urls.py, templates, tests and a README to fill in. The folder is picked up
automatically (settings discover every folder in modules/), so the next steps are:

    python manage.py makemigrations library
    python manage.py migrate
"""
import re
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

FILES = {
    "__init__.py": "",
    "apps.py": '''from django.apps import AppConfig


class {Class}Config(AppConfig):
    name = "modules.{key}"
    label = "{key}"
    verbose_name = "{Title}"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import module  # noqa: F401  registers the module
        from . import handlers  # noqa: F401  subscribes to events
''',
    "module.py": '''"""Plugs {Title} into the portals: menu items, dashboard cards, search, demo data."""
from core.modules import FCBModule, NavItem, register


@register
class {Class}Module(FCBModule):
    key = "{key}"
    title = "{Title}"
    description = "One line about what this module does."
    depends_on = ("core",)

    def nav_items(self):
        return [
            NavItem("{Title}", "{key}:home", "sparkles", "office", order=500, section="Operations"),
        ]

    def events_emitted(self):
        return []
''',
    "models.py": '''"""Tables for {Title}. Keep business rules in services.py, not here."""
from django.db import models

from core.models import UUIDModel
''',
    "services.py": '''"""Business rules for {Title}. Views, commands and handlers call these functions.

Every function says what it does, what it needs, what it returns, and which events it publishes.
"""
''',
    "selectors.py": '''"""Read-only queries for {Title}."""
''',
    "permissions.py": '''"""Who can do what in {Title}."""
''',
    "handlers.py": '''"""Reactions to events published by other modules.

    from core import events

    @events.subscribe("booking.approved")
    def on_booking_approved(booking_id):
        ...
"""
''',
    "views.py": '''"""Pages for {Title}. Views stay thin: check access, call a service, render."""
from django.shortcuts import render

from core.permissions import portal_view


@portal_view("office")
def home(request):
    return render(request, "{key}/home.html", {{}})
''',
    "urls.py": '''from django.urls import path

from . import views

app_name = "{key}"

urlpatterns = [
    path("portal/{key}/", views.home, name="home"),
]
''',
    "admin.py": "from django.contrib import admin  # noqa: F401\n",
    "migrations/__init__.py": "",
    "tests/__init__.py": "",
    "tests/test_services.py": '''import pytest


@pytest.mark.django_db
def test_module_is_registered():
    from core.modules import registry

    assert registry.get("{key}") is not None
''',
    "templates/{key}/home.html": '''{{% extends "portals/base_portal.html" %}}
{{% block title %}}{Title}{{% endblock %}}
{{% block content %}}
{{% include "ui/components/page_header.html" with title="{Title}" lead="Describe what people do here." %}}
{{% include "ui/components/empty.html" with icon="sparkles" title="Nothing here yet" text="This module was just created." %}}
{{% endblock %}}
''',
    "README.md": '''# {Title} (`{key}`)

## Purpose
One paragraph: what problem this solves and for whom.

## Models
- `ModelName`: what one row means.

## Pages
| URL | Who | What |
|-----|-----|------|
| `/portal/{key}/` | Office | Home |

## Rules (`services.py`)
- `services.do_something(...)`: what it does, what it needs, what it returns, which events it publishes.

## Events
- Publishes: none yet.
- Listens to: none yet.

## Settings the office can change without code
None.

## Demo data
None yet.

## Tests
`pytest modules/{key}`: what the tests cover.

## Known limits
None yet.

Before you call this module finished: tests for every rule, and a row in the permission matrix.
''',
}


class Command(BaseCommand):
    help = "Create a new feature module folder under modules/."

    def add_arguments(self, parser):
        parser.add_argument("key", help="Short lowercase name, e.g. library")
        parser.add_argument("--title", help='Human title, e.g. "Library"')

    def handle(self, *args, **options):
        key = options["key"].strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,30}", key):
            raise CommandError("Use lowercase letters, digits and underscores, starting with a letter.")
        target = Path(settings.BASE_DIR) / "modules" / key
        if target.exists():
            raise CommandError(f"modules/{key} already exists.")
        title = options.get("title") or key.replace("_", " ").capitalize()
        klass = "".join(part.capitalize() for part in key.split("_"))
        for relative, body in FILES.items():
            path = target / relative.format(key=key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body.format(key=key, Title=title, Class=klass), encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"Created modules/{key}/"))
        self.stdout.write("Next: fill in README.md, add models, then run")
        self.stdout.write(f"  python manage.py makemigrations {key} && python manage.py migrate")
