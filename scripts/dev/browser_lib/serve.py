"""Start the development server for the copy of the site (run by scripts/dev/browser_check.py, not by hand).

    python scripts/dev/browser_lib/serve.py PORT

The environment names the throwaway folder (FCB_BROWSER_CHECK_DIR) and the site's address (SITE_URL). When FCB_BROWSER_FAKE_GOOGLE is 1 the
server's own calls to Google are answered by a pretend Google (browser_lib/fake_google_provider.py) before the server starts, so the real
sign-in code runs and nothing leaves the computer.
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def main():
    port = int(sys.argv[1])
    sys.path[:0] = [str(ROOT), str(HERE.parent)]
    os.environ["DJANGO_SETTINGS_MODULE"] = "browser_lib.settings"
    if os.environ.get("FCB_BROWSER_FAKE_GOOGLE") == "1":
        from browser_lib import fake_google_provider

        fake_google_provider.install()
    from django.core.management import execute_from_command_line

    execute_from_command_line(["manage.py", "runserver", f"127.0.0.1:{port}", "--noreload"])


if __name__ == "__main__":
    main()
