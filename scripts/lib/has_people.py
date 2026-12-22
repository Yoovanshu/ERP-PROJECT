"""Prints "yes" if the database already has people in it, "no" if it is empty. Used by scripts/setup.sh to decide
whether demo data may be added (it never is, once real people exist)."""
import os
import sys
from pathlib import Path

import django

# Run as a plain script, Python looks next to this file, not in the project folder: point it at the project.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
django.setup()

from core.models import User  # noqa: E402  (needs django.setup() first)

print("yes" if User.objects.exists() else "no")
