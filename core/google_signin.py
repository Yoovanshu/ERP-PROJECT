"""Sign in with a university Google account (OpenID Connect, authorization code flow with state, nonce and PKCE).

Authlib's Django client does the protocol: it builds the address Google needs, keeps `state`, `nonce` and the PKCE verifier in the
session, exchanges the code and checks the ID token (signature from Google's published keys, issuer, audience, expiry and nonce).
This module adds the rules of the department:

- It is on only when `GOOGLE_OIDC_CLIENT_ID`, `GOOGLE_OIDC_CLIENT_SECRET` and `GOOGLE_ALLOWED_DOMAINS` are all set (`enabled()`).
- Google counts as the FIRST step. Staff and anyone with two-step sign-in on still enter their code afterwards (or use a passkey).
- Only an EXISTING, ACTIVE account can sign in this way, matched by email. No account is ever created.
- `email_verified` must be true, and BOTH the domain of the email and the `hd` claim (the Google Workspace domain) must be in
  `GOOGLE_ALLOWED_DOMAINS`. Domains are compared exactly: `du.ac.in` does not allow `sub.du.ac.in`.
- It asks Google for the scope `openid email` and nothing else (data minimisation, DPDP Act 2023): the name, the picture and the language of the person are
  not asked for and are never stored. Google's documented claims for an ID token list `hd` ("the domain associated with the Google Workspace or Cloud
  organisation of the user, provided only if the user belongs to one") as a claim of its own, not one that the `profile` scope adds; `email` and
  `email_verified` come with the `email` scope. So `hd` is expected to arrive with `openid email`, and the check on it stays. THE UNIVERSITY SHOULD CONFIRM
  THIS IN THE FIRST REAL TEST. A refusal of a genuine university account for the reason `hd` in the audit log means `hd`
  did not arrive: then the email domain alone is the rule (remove the `hd` check below, keep a comment saying why).

The views are in `core/views_google.py`.
"""
from authlib.integrations.django_client import OAuth
from django.conf import settings
from django.urls import reverse

from .models import User
from .signin_guard import normalise

METADATA_URL = "https://accounts.google.com/.well-known/openid-configuration"
ISSUERS = ["https://accounts.google.com", "accounts.google.com"]
TIMEOUT_SECONDS = 10  # a slow Google must not hold a web worker for long
SCOPE = "openid email"  # no "profile": the person's name and picture are not needed to match an existing account by email
_clients = {}


class Refusal(Exception):
    """A Google sign-in that must not go on. `reason` is a short code for the logs, `message` the sentence for the person,
    `status` the HTTP status of the page, `email` the address Google vouched for (when there was one)."""

    def __init__(self, reason, message, status=403, email=""):
        super().__init__(reason)
        self.reason, self.message, self.status, self.email = reason, message, status, email


def allowed_domains():
    """The allowed domains, lower-cased."""
    return tuple(domain.strip().lower() for domain in settings.GOOGLE_ALLOWED_DOMAINS if domain.strip())


def enabled():
    """True when Google sign-in is switched on: client id, secret and at least one allowed domain are all set."""
    return bool(settings.GOOGLE_OIDC_CLIENT_ID and settings.GOOGLE_OIDC_CLIENT_SECRET and allowed_domains())


def redirect_uri():
    """The address Google sends the person back to. Built from SITE_URL, never from the request, so a forged Host header changes nothing."""
    return f"{settings.SITE_URL}{reverse('core:google_callback')}"


def client():
    """The Authlib client for Google. One per client id and secret is kept, so Google's address book (the discovery document) and its
    signing keys are fetched once, not for every sign-in. Authlib fetches the keys again by itself when Google rotates them."""
    key = (settings.GOOGLE_OIDC_CLIENT_ID, settings.GOOGLE_OIDC_CLIENT_SECRET)
    if key not in _clients:
        registry = OAuth()
        registry.register(
            name="google",
            client_id=key[0],
            client_secret=key[1],
            server_metadata_url=METADATA_URL,
            client_kwargs={"scope": SCOPE, "code_challenge_method": "S256", "default_timeout": TIMEOUT_SECONDS},
        )
        _clients[key] = registry.create_client("google")
    return _clients[key]


def forget_clients():
    """Drop the kept clients (the tests use this; a settings change in a running site needs a restart anyway)."""
    _clients.clear()


def claims_options():
    """What Authlib must check in the ID token besides the signature, expiry and nonce: the issuer is Google's, and the audience is OUR client id.

    Authlib does not check the audience unless it is told to, so it is stated here. A token made for another application is refused.
    """
    return {"iss": {"values": ISSUERS}, "aud": {"essential": True, "value": settings.GOOGLE_OIDC_CLIENT_ID}}


def authorize_hint():
    """Extra parameters for Google's sign-in address: a hint at the domain (one allowed domain, or any Workspace domain) and a chooser.

    They only shape what Google shows. The real checks are in `account_for` and cannot be skipped by changing the address.
    """
    domains = allowed_domains()
    return {"hd": domains[0] if len(domains) == 1 else "*", "prompt": "select_account"}


def account_for(claims):
    """The active account that these ID token claims may sign in as. Raises `Refusal` for everything else.

    Checks, in this order: an email is present; Google says it is verified; the email's domain is allowed; the `hd` claim is allowed
    (a personal gmail.com account has no `hd`); an account with that email exists (case does not matter), is unique and is active.
    The message for an unknown or inactive account is the same, so it does not say which one it was.
    """
    email = normalise(claims.get("email"))
    if not email or "@" not in email:
        raise Refusal("no_email", "Google did not share an email address, so we cannot tell who you are.")
    verified = claims.get("email_verified")
    if verified is not True and str(verified).lower() != "true":
        raise Refusal("unverified", "Google says this email address is not verified, so it cannot be used to sign in.", email=email)
    domains = allowed_domains()
    if email.rsplit("@", 1)[1] not in domains:
        raise Refusal("email_domain", "That is not a university Google account. Choose your university address, or sign in with your password.", email=email)
    if str(claims.get("hd") or "").strip().lower() not in domains:
        raise Refusal("hd", "That is not a university Google account. Choose your university address, or sign in with your password.", email=email)
    matches = list(User.objects.filter(email__iexact=email).order_by("pk")[:2])
    if len(matches) != 1 or not matches[0].is_active:
        raise Refusal("no_account", "There is no account for this address. Ask the department office for an invitation.", email=email)
    return matches[0]
