"""Print the encryption key an old server has been using without knowing it: the one worked out from SECRET_KEY.

A server that was started with FIELD_ENCRYPTION_KEY empty encrypted every restricted answer and two-step secret with a key made from SECRET_KEY. Production
now refuses to start that way. To keep the data readable, run this ONCE, before anyone changes SECRET_KEY and before the update is installed, and keep the
printed key in FIELD_ENCRYPTION_KEYS_OLD.

    docker compose -f compose.prod.yaml exec web python scripts/lib/derived_field_key.py

It reads SECRET_KEY from the environment, uses only the standard library, loads no settings and touches no database, so it works on every version. It prints
the key on its own line (standard output) and a reminder on standard error. The key is a secret: write it into .env and a password manager, not into a chat or a ticket.
The same formula is `core.crypto.derived_field_key`; a test keeps the two equal.
"""
import base64
import hashlib
import os
import sys


def derived_field_key(secret_key):
    return base64.urlsafe_b64encode(hashlib.sha256(secret_key.encode()).digest()).decode()


if __name__ == "__main__":
    secret = os.environ.get("SECRET_KEY", "")
    if not secret:
        sys.exit("SECRET_KEY is not set in this environment, so there is nothing to work out. Run it inside the web container: it already has .env.")
    sys.stderr.write("This is the key worked out from SECRET_KEY. Keep it secret. Use it only if FIELD_ENCRYPTION_KEY was empty on this server.\n")
    print(derived_field_key(secret))
