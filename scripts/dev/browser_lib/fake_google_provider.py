"""A pretend Google for the browser check, in two halves that work together without sharing any state.

SERVER half (`install()`, called by serve.py before the development server starts). It answers the three addresses Authlib asks Google for, in the
same way `core/tests/fake_google.py` does for the unit tests (it reuses that file's key, discovery document and reply builder), and refuses any other
address, so nothing can reach the network from the server. The real Authlib code runs: the signature, issuer, audience, expiry and nonce of the ID token
are really checked. The one difference from the unit test: the token address does not need to be told in advance what the person is. The `code` that the
browser brings back carries it (base64 of a small JSON: the email, the `hd`, whether Google calls it verified, and the nonce).

BROWSER half (`google_route(choice)`). The site's "Sign in with Google" link sends the browser to accounts.google.com. Playwright answers that visit with a
redirect back to the site's own callback, carrying the `state` it was sent and a `code` that says which person "chose" their account (see the function for
why this is done one hop earlier than the visit itself). `choice` is a dict the check changes between attempts: {"email": ..., "hd": ..., "verified": True}.

This is test equipment: it lives under scripts/dev and is never imported by the site.
"""
import base64
import json
import os
import re
import time
from urllib.parse import parse_qs, quote, urlsplit

GOOGLE_AUTH = "https://accounts.google.com/"
START_PAGE = re.compile(r".*/accounts/google/(\?.*)?$")  # the site's own "Sign in with Google" address, not the callback


def encode_code(choice, nonce):
    """The `code` the pretend Google hands back: the person who 'chose' their account, and the nonce Google was asked to put in the ID token."""
    payload = {"email": choice["email"], "hd": choice.get("hd"), "verified": choice.get("verified", True), "nonce": nonce, "sub": choice.get("sub", "1130000000000000009")}
    return base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii").rstrip("=")


def decode_code(code):
    padded = code + "=" * (-len(code) % 4)
    return json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))


def install():
    """Replace `requests.Session.request` in THIS process (the server) so that Google's three addresses are answered by the pretend Google."""
    import django

    django.setup()
    import requests
    from joserfc import jwt

    from core.google_signin import METADATA_URL
    from core.tests.fake_google import ACCESS_TOKEN, DISCOVERY, JWKS_URL, TOKEN_URL, at_hash, reply, signing_key

    client_id = os.environ.get("GOOGLE_OIDC_CLIENT_ID", "")

    def fake_request(self, method, url, **kwargs):
        if url == METADATA_URL:
            return reply(DISCOVERY)
        if url == JWKS_URL:
            return reply({"keys": [signing_key().as_dict(private=False)]})
        if url == TOKEN_URL:
            body = kwargs.get("data")
            fields = parse_qs(body) if isinstance(body, str) else {key: [value] for key, value in dict(body or {}).items()}
            try:
                who = decode_code(fields["code"][0])
            except Exception:  # noqa: BLE001 - not a code this pretend Google made
                return reply({"error": "invalid_grant", "error_description": "Bad code"}, 400)
            now = int(time.time())
            claims = {"iss": "https://accounts.google.com", "aud": client_id, "azp": client_id, "sub": who["sub"], "email": who["email"],
                      "email_verified": who["verified"], "hd": who["hd"], "nonce": who["nonce"], "iat": now, "exp": now + 3600, "at_hash": at_hash(ACCESS_TOKEN)}
            claims = {name: value for name, value in claims.items() if value is not None}
            key = signing_key()
            token = jwt.encode({"alg": "RS256", "kid": key.kid, "typ": "JWT"}, claims, key)
            return reply({"access_token": ACCESS_TOKEN, "token_type": "Bearer", "expires_in": 3599, "scope": "openid email", "id_token": token})
        raise requests.ConnectionError(f"The browser check does not allow a call to {method} {url}")

    requests.Session.request = fake_request


def google_route(choice):
    """A Playwright route handler for the site's own `/accounts/google/` address (register it with `context.route(START_PAGE, handler)`).

    Playwright does not hand a request to a route handler when it is a hop of a redirect, and the visit to accounts.google.com IS the next hop of the
    site's redirect (so a route on accounts.google.com never fires, and the browser would really go to Google). So the handler stands on the hop before:
    it lets the real site answer (the real Authlib code builds the address for Google and sets the session cookie that remembers `state`, `nonce` and the
    PKCE verifier), reads where the site was sending the browser, and, instead of letting the browser go to accounts.google.com, answers with a redirect back to
    the site's callback carrying the `state` it was sent and a `code` that says which person "chose" their account. The cookie from the real answer is kept.
    `choice` is a dict the check changes between attempts; `choice["state"]` (when set) replaces the state, to play a forged return.
    """

    def handler(route):
        response = route.fetch(max_redirects=0)
        where = response.headers.get("location", "")
        if not where.startswith(GOOGLE_AUTH):  # the site did not send the browser to Google (Google sign-in is off, or the person is signed in)
            route.fulfill(response=response)
            return
        query = {key: values[0] for key, values in parse_qs(urlsplit(where).query).items()}
        code = encode_code(choice, query.get("nonce", ""))
        state = choice.get("state") or query["state"]
        headers = dict(response.headers)
        headers["location"] = f"{query['redirect_uri']}?code={quote(code)}&state={quote(state)}"
        route.fulfill(response=response, headers=headers)

    return handler
