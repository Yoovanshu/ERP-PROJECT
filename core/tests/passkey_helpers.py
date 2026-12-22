"""Shared steps for the passkey tests: sign in, confirm it is you, add a passkey, sign in with it."""
import json
import re

from django.test import Client

from core.tests.helpers import PASSWORD, sign_in
from core.tests.soft_authenticator import SoftAuthenticator

SECURITY_LINE = re.compile(
    r"^FCB-SECURITY event=(auth_failure|lockout|rate_limited) kind=(login|two_step|reset|welcome|demo|google|passkey) ip=(\S+)"
    r"(?: account=(\S+))?$"
)
URLS = {
    "register_options": "/accounts/passkeys/register/options/",
    "register_verify": "/accounts/passkeys/register/verify/",
    "sign_in_options": "/accounts/passkeys/sign-in/options/",
    "sign_in_verify": "/accounts/passkeys/sign-in/verify/",
    "two_step_options": "/accounts/passkeys/two-step/options/",
    "two_step_verify": "/accounts/passkeys/two-step/verify/",
}


def post_json(client, url, body=None, **extra):
    """Post JSON the way passkeys.js does and return (response, parsed answer)."""
    response = client.post(url, data=json.dumps(body or {}), content_type="application/json", **extra)
    return response, response.json()


def signed_in(user, password=PASSWORD):
    """A browser that typed the password of `user` (for an account without two-step sign-in this is a full sign-in)."""
    client = Client()
    assert sign_in(client, user.email, password).status_code == 302
    return client


def confirm(client, password=PASSWORD):
    """Confirm it is you with the password, which opens the 10-minute window."""
    return client.post("/accounts/confirm/", {"password": password})


def add_passkey(client, name="My iPhone", device=None, counter_start=0):
    """Add a passkey from a signed-in, confirmed browser. Returns (device, the Passkey row's id as base64url)."""
    device = device or SoftAuthenticator()
    response, answer = post_json(client, URLS["register_options"], {"name": name})
    assert response.status_code == 200 and answer["ok"], answer
    response, answer = post_json(client, URLS["register_verify"], {"credential": device.create(answer["options"])})
    assert response.status_code == 200 and answer["ok"], answer
    return device


def sign_in_with(device, counter=1, client=None, query="", **overrides):
    """Sign in (first and second step) with a passkey from a browser that is not signed in. Returns (client, response, answer)."""
    client = client or Client()
    _, answer = post_json(client, URLS["sign_in_options"])
    assert answer["ok"], answer
    response, answer = post_json(client, URLS["sign_in_verify"] + query, {"credential": device.get(answer["options"], counter=counter, **overrides)})
    return client, response, answer
