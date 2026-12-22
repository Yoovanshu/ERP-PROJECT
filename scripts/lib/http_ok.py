"""Exit code 0 if the address answers with a normal page (any status below 500), otherwise 1. Used by scripts/app.sh to
know when the site is ready.

    python scripts/lib/http_ok.py http://127.0.0.1:8000/accounts/login/
"""
import sys
import urllib.error
import urllib.request

if __name__ == "__main__":
    # No proxy: this only ever talks to the same computer, whatever the network settings say.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(sys.argv[1], timeout=3) as response:
            sys.exit(0 if response.status < 500 else 1)
    except urllib.error.HTTPError as error:
        sys.exit(0 if error.code < 500 else 1)
    except Exception:  # noqa: BLE001 - not up yet, refused, timed out: all mean "not ready"
        sys.exit(1)
