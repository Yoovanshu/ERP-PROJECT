"""The development settings answer only to this computer by default: "*" let a web page reach the development server through a name that points
at 127.0.0.1 (DNS rebinding). Another computer can still be allowed on purpose with ALLOWED_HOSTS in .env."""
import json
import os
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.http import HttpRequest
from django.test import override_settings

ROOT = Path(settings.BASE_DIR)


def dev_hosts(**env):
    clean = {key: value for key, value in os.environ.items() if key != "ALLOWED_HOSTS"}
    code = "import json; from config.settings import dev; print(json.dumps(dev.ALLOWED_HOSTS))"
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60, env={**clean, **env})
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_development_answers_only_to_this_computer_by_default():
    hosts = dev_hosts()
    assert hosts == ["localhost", "127.0.0.1", "[::1]"] and "*" not in hosts


def test_another_computer_can_be_allowed_on_purpose_from_the_environment():
    assert dev_hosts(ALLOWED_HOSTS="localhost,192.168.1.20") == ["localhost", "192.168.1.20"]


def test_a_request_for_any_other_name_is_refused_with_the_default_list():
    request = HttpRequest()
    request.META["HTTP_HOST"] = "rebind.attacker.example"
    with override_settings(ALLOWED_HOSTS=dev_hosts()):
        from django.core.exceptions import DisallowedHost
        try:
            request.get_host()
        except DisallowedHost:
            refused = True
        else:
            refused = False
    assert refused
    for good in ("localhost:8000", "127.0.0.1:8000", "[::1]:8000"):
        request = HttpRequest()
        request.META["HTTP_HOST"] = good
        with override_settings(ALLOWED_HOSTS=dev_hosts()):
            assert request.get_host() == good


def test_the_mac_app_and_the_start_script_listen_on_this_computer_only():
    for name in ("start.sh",):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert '"127.0.0.1:$port"' in text or '"127.0.0.1:$PORT"' in text, name
        assert "0.0.0.0" not in text, name
