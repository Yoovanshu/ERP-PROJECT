"""The GitHub workflow for the tests holds a read-only token."""
import re
from pathlib import Path

import yaml
from django.conf import settings

ROOT = Path(settings.BASE_DIR)
FLOWS = ROOT / ".github" / "workflows"


def load(name):
    return yaml.safe_load((FLOWS / name).read_text(encoding="utf-8"))


def run_scripts(workflow):
    return [step["run"] for job in workflow["jobs"].values() for step in job["steps"] if "run" in step]


def test_the_tests_workflow_holds_a_read_only_token_and_leaves_none_in_the_checkout():
    workflow = load("tests.yml")
    assert workflow["permissions"] == {"contents": "read"}
    assert not any("permissions" in job for job in workflow["jobs"].values())  # no job asks for more
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            if step.get("uses", "").startswith("actions/checkout"):
                assert step["with"]["persist-credentials"] is False
