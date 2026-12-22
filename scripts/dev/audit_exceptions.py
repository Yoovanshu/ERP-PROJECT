"""Known weaknesses the package scan may skip, each with a written reason and an end date.

    python scripts/dev/audit_exceptions.py      prints: --ignore-vuln CVE-... (nothing when the list is empty or every date has passed)

Used by scripts/dev/security_scan.sh and by the `tests` workflow. An exception is only for a weakness that has NO fixed version and that this
site cannot reach. After its last day it is not printed any more, so the scan fails again and someone has to look: is there a fix now?
"""
import datetime

EXCEPTIONS = [
    # (advisory, last day it is skipped, why)
    ("CVE-2026-137940", datetime.date(2027, 1, 22),
     "Pillow 13.0.0, no fixed version on Tuesday, 22 December 2026. Only PIL.ImageMath is affected (a division by -1 can crash the process). "
     "Neither this project nor any package it installs uses ImageMath; core/tests/test_audit_exceptions.py checks our own code."),
]


def arguments(today=None):
    """The pip-audit arguments for the exceptions that still hold on `today`."""
    today = today or datetime.date.today()
    found = []
    for advisory, last_day, _ in EXCEPTIONS:
        if today <= last_day:
            found += ["--ignore-vuln", advisory]
    return found


if __name__ == "__main__":
    print(" ".join(arguments()))
