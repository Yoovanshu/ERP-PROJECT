"""Small helpers for the sign-in and session tests."""
import re

PASSWORD = "fcb-test-2026"  # the password conftest.make_user gives everyone
# What a test must add to the environment to start config.settings.prod in a fresh process: production refuses an empty encryption key and an email
# backend that only prints (config/settings/prod.py). The key is a throwaway made for the tests.
FIELD_KEY = "dGVzdC1vbmx5LWtleS1ub3QtYS1zZWNyZXQtMDAwMDA="
PRODUCTION_ENV = {"FIELD_ENCRYPTION_KEY": FIELD_KEY, "EMAIL_BACKEND": "django.core.mail.backends.smtp.EmailBackend"}
SECURITY_LINE = re.compile(
    r"^FCB-SECURITY event=(auth_failure|lockout|rate_limited) kind=(login|two_step|reset|welcome|demo) ip=(\S+)"
    r"(?: account=(\S+))?$"
)


def sign_in(client, email, password=PASSWORD, **extra):
    """Post the sign-in form the way a browser does."""
    return client.post("/accounts/login/", {"username": email, "password": password}, **extra)


def fail_sign_in(client, email, times, **extra):
    """Type a wrong password `times` times. Returns the last response."""
    response = None
    for _ in range(times):
        response = sign_in(client, email, "wrong-password-1", **extra)
    return response


def security_lines(caplog):
    """The FCB-SECURITY lines written so far, as plain text."""
    return [record.getMessage() for record in caplog.records if record.name == "fcb.security"]
