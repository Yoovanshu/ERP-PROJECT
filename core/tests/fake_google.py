"""A pretend Google for tests. No test may reach the network: this answers the three addresses Authlib asks for, and fails on any other.

It answers Google's discovery document, its signing keys (a real RSA key made here) and the token address (it returns an ID token
signed with that key). So the real Authlib code runs, and the real checks of the signature, issuer, audience, expiry and nonce happen.

    google = FakeGoogle(CLIENT_ID)                 # patches requests.Session.request for the test
    params = begin(client)                         # the person clicks "Sign in with Google"; params are what we sent to Google
    response = finish(client, google, params, email="asha@du.ac.in")   # Google sends the person back
"""
import base64
import hashlib
import json
import time
from functools import lru_cache
from urllib.parse import parse_qs, urlsplit

import requests
from joserfc import jwt
from joserfc.jwk import RSAKey

from core.google_signin import METADATA_URL

CLIENT_ID = "client-123.apps.googleusercontent.com"
CLIENT_SECRET = "secret-xyz"
DOMAINS = ["du.ac.in", "commerce.du.ac.in"]
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ACCESS_TOKEN = "ya29.access-token-for-tests"
DISCOVERY = {
    "issuer": "https://accounts.google.com", "authorization_endpoint": AUTH_URL, "token_endpoint": TOKEN_URL, "jwks_uri": JWKS_URL,
    "id_token_signing_alg_values_supported": ["RS256"], "code_challenge_methods_supported": ["plain", "S256"],
    "response_types_supported": ["code"], "scopes_supported": ["openid", "email", "profile"],
}


@lru_cache(maxsize=4)
def signing_key(kid="google-test-key"):
    """A real RSA key. Made once per test run: generating one takes a moment."""
    return RSAKey.generate_key(2048, parameters={"kid": kid, "use": "sig", "alg": "RS256"})


def reply(payload, status=200):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(payload).encode("utf-8")
    response.headers["Content-Type"] = "application/json"
    return response


def at_hash(access_token):
    return base64.urlsafe_b64encode(hashlib.sha256(access_token.encode()).digest()[:16]).rstrip(b"=").decode()


class FakeGoogle:
    """Installs itself in place of `requests.Session.request` (undone at the end of the test) and records every call."""

    def __init__(self, monkeypatch, client_id=CLIENT_ID):
        self.client_id, self.calls, self.next_token, self.down = client_id, [], None, False
        monkeypatch.setattr(requests.Session, "request", self._request)

    def _request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        if self.down:
            raise requests.ConnectionError("Google is not reachable (a test)")
        if url == METADATA_URL:
            return reply(DISCOVERY)
        if url == JWKS_URL:
            return reply({"keys": [signing_key().as_dict(private=False)]})
        if url == TOKEN_URL:
            if self.next_token is None:
                return reply({"error": "invalid_grant", "error_description": "Bad code"}, 400)
            return reply({"access_token": ACCESS_TOKEN, "token_type": "Bearer", "expires_in": 3599, "scope": "openid email", "id_token": self.next_token})
        raise AssertionError(f"A test tried to reach the network: {method} {url}")

    def token_request(self):
        """The form fields sent to the token address (the last call to it), as a dict of single values."""
        body = [call for call in self.calls if call["url"] == TOKEN_URL][-1].get("data")
        fields = parse_qs(body) if isinstance(body, str) else {key: [value] for key, value in dict(body or {}).items()}
        return {key: values[0] for key, values in fields.items()}

    def id_token(self, params, key=None, **overrides):
        """An ID token for the person who just started a sign-in (`params` from `begin`), with `overrides` changing or removing claims."""
        now = int(time.time())
        claims = {
            "iss": "https://accounts.google.com", "aud": self.client_id, "azp": self.client_id, "sub": "1130000000000000001",
            "email": "asha.rao@du.ac.in", "email_verified": True, "hd": "du.ac.in", "name": "Asha Rao", "nonce": params["nonce"],
            "iat": now, "exp": now + 3600, "at_hash": at_hash(ACCESS_TOKEN),
        }
        claims.update(overrides)
        claims = {name: value for name, value in claims.items() if value is not None}
        used = key or signing_key()
        return jwt.encode({"alg": "RS256", "kid": used.kid, "typ": "JWT"}, claims, used)

    def queue(self, params, key=None, **overrides):
        """Make the token address return an ID token with these claims."""
        self.next_token = self.id_token(params, key=key, **overrides)


def begin(client, next_url=None):
    """The person clicks "Sign in with Google": returns the query Authlib sent to Google, as a dict of single values."""
    response = client.get("/accounts/google/" + (f"?next={next_url}" if next_url else ""))
    assert response.status_code == 302 and response.url.startswith(AUTH_URL), response.status_code
    return {key: values[0] for key, values in parse_qs(urlsplit(response.url).query).items()}


def finish(client, google, params, key=None, state=None, **claims):
    """Google sends the person back with a code. `claims` change the ID token Google returns. Returns the response."""
    google.queue(params, key=key, **claims)
    return client.get("/accounts/google/callback/", {"code": "auth-code", "state": state or params["state"]})
