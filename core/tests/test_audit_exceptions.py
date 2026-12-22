"""The exceptions of the package scan (scripts/dev/audit_exceptions.py): dated, reasoned, used by both scans, and still true for our code."""
import datetime
import runpy
from pathlib import Path

from django.conf import settings

ROOT = Path(settings.BASE_DIR)
SCRIPT = runpy.run_path(str(ROOT / "scripts" / "dev" / "audit_exceptions.py"))


def test_an_exception_stops_working_after_its_last_day():
    for advisory, last_day, reason in SCRIPT["EXCEPTIONS"]:
        assert len(reason) > 60, advisory
        assert advisory in SCRIPT["arguments"](last_day)
        assert advisory not in SCRIPT["arguments"](last_day + datetime.timedelta(days=1))


def test_both_scans_read_the_same_list():
    for path in ("scripts/dev/security_scan.sh", ".github/workflows/tests.yml"):
        assert "scripts/dev/audit_exceptions.py" in (ROOT / path).read_text(encoding="utf-8"), path


def test_our_code_does_not_use_the_part_of_pillow_the_exception_is_about():
    name = "Image" + "Math"
    for folder in ("core", "modules", "portals", "ui", "config"):
        for path in (ROOT / folder).rglob("*.py"):
            if "tests" not in path.parts:
                assert name not in path.read_text(encoding="utf-8"), path
