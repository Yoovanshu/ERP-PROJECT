"""Shared sample values for the Service Desk safety tests."""
from pathlib import Path

from django.conf import settings

PROFILE = {"fathers_name": "Ravi Rao", "mothers_name": "Sunita Rao", "date_of_birth": "2003-05-12", "gender": "Female", "blood_group": "B+"}
FONT = Path(settings.BASE_DIR) / "ui" / "static" / "ui" / "fonts" / "instrument-sans.woff2"
