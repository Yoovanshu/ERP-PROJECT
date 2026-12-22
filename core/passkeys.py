"""Passkeys: adding one, signing in with one, removing one. Every rule is here; the views in `core/views_passkeys.py` only call it.

A passkey is a WebAuthn credential. The browser and the person's phone, laptop or security key do the cryptography; this
module asks the `webauthn` package (py_webauthn) to build the options and to check the answers.

    options = passkeys.registration_options(request, user, "My iPhone")   # JSON for navigator.credentials.create()
    passkey = passkeys.register(request, user, credential_json)           # checks the answer and stores the PUBLIC key
    options = passkeys.authentication_options(request, user=None)         # JSON for navigator.credentials.get()
    passkey = passkeys.authenticate(request, credential_json)             # who signed in, or PasskeyError
    passkeys.retire(passkey, by=user)                                     # "Remove": the row stays, retired_at is set

Rules that never bend:

- User verification is REQUIRED (Face ID, Touch ID, Windows Hello, or a PIN on a security key), so one passkey counts as both sign-in
  steps. Authenticators of every kind are allowed (the phone, the laptop or a security key): `authenticatorAttachment` is not set.
- The relying party id is the host of `SITE_URL` (setting `WEBAUTHN_RP_ID` overrides it) and the expected origin is `SITE_URL`
  (`WEBAUTHN_ORIGIN` overrides it).
- A challenge lives in the session, works once, and expires after five minutes.
- A retired passkey never verifies. The sign count must go up, unless both the stored and the reported count are 0 (many phones
  always report 0). The new count is saved with one conditional UPDATE, so two requests with the same answer cannot both pass.
- Only the public key is stored. Nothing secret goes in the audit log.
"""
import logging
import time
from urllib.parse import urlsplit

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from webauthn import generate_authentication_options, generate_registration_options, verify_authentication_response, verify_registration_response
from webauthn.helpers import (
    base64url_to_bytes,
    bytes_to_base64url,
    generate_user_handle,
    options_to_json_dict,
    parse_authentication_credential_json,
    parse_authenticator_data,
)
from webauthn.helpers.exceptions import InvalidAuthenticationResponse, InvalidRegistrationResponse, WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from . import audit
from .models import Passkey
from .outbox import queue_email

logger = logging.getLogger("fcb.passkeys")

CHALLENGE_SESSION_KEY = "passkey_challenge"
CHALLENGE_SECONDS = 5 * 60
MAX_ACTIVE = 10
TIMEOUT_MS = 120_000  # two minutes: enough to find a phone and use it
TRANSPORTS = {item.value for item in AuthenticatorTransport}


class PasskeyError(Exception):
    """A passkey step did not work. `reason` is a short code for the logs (never shown), `message` is the sentence for the person,
    `user` is the account the attempt named when it could be found."""

    def __init__(self, reason, message="That passkey did not work.", user=None):
        super().__init__(reason)
        self.reason, self.message, self.user = reason, message, user


# --- who we are to the browser -----------------------------------------------------------------

def rp_id():
    """The relying party id: `WEBAUTHN_RP_ID`, or the host of `SITE_URL` (`localhost` on a laptop)."""
    return settings.WEBAUTHN_RP_ID or urlsplit(settings.SITE_URL).hostname or "localhost"


def origin():
    """The origin the browser must report: `WEBAUTHN_ORIGIN`, or `SITE_URL` (scheme, host and port, no path)."""
    return settings.WEBAUTHN_ORIGIN or settings.SITE_URL


def active_for(user):
    """The person's passkeys that have not been removed, oldest first."""
    return Passkey.objects.filter(user=user, retired_at__isnull=True)


def _descriptors(user):
    rows = []
    for row in active_for(user):
        transports = [AuthenticatorTransport(t) for t in row.transports if t in TRANSPORTS] or None
        rows.append(PublicKeyCredentialDescriptor(id=base64url_to_bytes(row.credential_id), transports=transports))
    return rows


# --- the challenge, kept in the session --------------------------------------------------------

def _remember(request, purpose, challenge, **extra):
    request.session[CHALLENGE_SESSION_KEY] = {"purpose": purpose, "challenge": bytes_to_base64url(challenge), "at": int(time.time()), **extra}


def _take(request, purpose):
    """The stored challenge for `purpose`, removed from the session so it works once. PasskeyError when missing, old or for another purpose."""
    stored = request.session.pop(CHALLENGE_SESSION_KEY, None)
    if not stored or stored.get("purpose") != purpose:
        raise PasskeyError("no_challenge", "That took too long or the page was out of date. Please try again.")
    if int(time.time()) - int(stored.get("at", 0)) > CHALLENGE_SECONDS:
        raise PasskeyError("challenge_expired", "That took too long. Please try again.")
    return stored


# --- adding a passkey --------------------------------------------------------------------------

def clean_name(name):
    """The person's label for a passkey, trimmed to 60 characters. Empty gives "My passkey"."""
    return " ".join((name or "").split())[:60] or "My passkey"


def registration_options(request, user, name):
    """The options for `navigator.credentials.create()` as a JSON-ready dict, and remember the challenge and the name in the session.

    Credentials the person already registered are listed in `excludeCredentials`, so the same authenticator cannot be added twice.
    Raises PasskeyError when the person already has `MAX_ACTIVE` passkeys.
    """
    if active_for(user).count() >= MAX_ACTIVE:
        raise PasskeyError("too_many", f"You can have up to {MAX_ACTIVE} passkeys. Remove one you no longer use first.", user)
    first = Passkey.objects.filter(user=user).order_by("created_at").first()
    handle = base64url_to_bytes(first.user_handle) if first else generate_user_handle()
    options = generate_registration_options(
        rp_id=rp_id(),
        rp_name=settings.WEBAUTHN_RP_NAME,
        user_id=handle,
        user_name=user.email,
        user_display_name=user.full_name or user.email,
        timeout=TIMEOUT_MS,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=_descriptors(user),
    )
    _remember(request, "register", options.challenge, user=user.pk, name=clean_name(name), handle=bytes_to_base64url(handle))
    return options_to_json_dict(options)


def register(request, user, credential):
    """Check the browser's answer to `registration_options` and store the new passkey. Returns the Passkey.

    `credential` is the JSON the browser made (a dict). The origin, the relying party id, the challenge and user verification are all
    checked. Writes the audit entry `passkey_added` and emails the person. Raises PasskeyError when anything is wrong, and when the
    passkey was already registered.
    """
    stored = _take(request, "register")
    if stored.get("user") != user.pk:
        raise PasskeyError("wrong_user", "That took too long or the page was out of date. Please try again.", user)
    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=base64url_to_bytes(stored["challenge"]),
            expected_rp_id=rp_id(),
            expected_origin=origin(),
            require_user_verification=True,
        )
    except (WebAuthnException, ValueError, KeyError, TypeError) as error:
        logger.info("Passkey registration refused for user %s: %s", user.pk, type(error).__name__)
        raise PasskeyError("invalid", "The passkey could not be checked. Nothing was added.", user) from error
    sent = credential.get("response", {}).get("transports") if isinstance(credential, dict) else None
    transports = sorted({t for t in sent if t in TRANSPORTS}) if isinstance(sent, list) else []
    try:
        with transaction.atomic():
            passkey = Passkey.objects.create(
                user=user,
                credential_id=bytes_to_base64url(verified.credential_id),
                public_key=verified.credential_public_key,
                sign_count=verified.sign_count,
                transports=transports,
                user_handle=stored["handle"],
                name=stored["name"],
            )
    except IntegrityError as error:
        raise PasskeyError("duplicate", "That passkey is already added.", user) from error
    audit.log("passkey_added", passkey, summary=f"Passkey added: {passkey.name}", actor=user, changes={"name": passkey.name})
    _email(user, "A passkey was added to your account", f'The passkey "{passkey.name}" was added to your FCB Digital Campus account.')
    return passkey


# --- signing in with a passkey -----------------------------------------------------------------

def authentication_options(request, user=None):
    """The options for `navigator.credentials.get()` as a JSON-ready dict, and remember the challenge in the session.

    With `user` (someone who has typed their password and now needs the second step) only that person's passkeys are offered. Without
    one, the list is empty and the browser lets the person pick a passkey it holds for this site (a discoverable credential).
    """
    options = generate_authentication_options(
        rp_id=rp_id(),
        timeout=TIMEOUT_MS,
        allow_credentials=_descriptors(user) if user is not None else None,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    _remember(request, "authenticate", options.challenge, user=user.pk if user is not None else None)
    return options_to_json_dict(options)


def _counter_went_back(credential, current):
    """True when the count in the answer is not above the stored one (and they are not both 0). Used only to say why, in the log."""
    try:
        reported = parse_authenticator_data(parse_authentication_credential_json(credential).response.authenticator_data).sign_count
    except (WebAuthnException, ValueError, TypeError, KeyError):
        return False
    return (reported > 0 or current > 0) and reported <= current


def authenticate(request, credential, expected_user=None):
    """Check a passkey answer and return the Passkey that signed in. The caller signs the person in.

    `expected_user` is the signed-in person at the second step; the passkey must be theirs. Without it any active passkey of an active
    account may sign in. Refuses (PasskeyError, with `.user` set when the account is known): an unknown or retired passkey, another
    person's passkey, a user handle that does not match, an inactive account, a wrong or old challenge, a bad signature, a missing user
    verification and a sign count that did not go up. On success the new sign count and `last_used_at` are saved.
    """
    stored = _take(request, "authenticate")
    if (stored.get("user") or None) != (expected_user.pk if expected_user is not None else None):
        raise PasskeyError("wrong_mode", "That took too long or the page was out of date. Please try again.", expected_user)
    try:
        parsed = parse_authentication_credential_json(credential)
    except (WebAuthnException, ValueError, KeyError, TypeError) as error:
        raise PasskeyError("malformed", user=expected_user) from error
    row = Passkey.objects.select_related("user").filter(credential_id=parsed.id).first()
    if row is None:
        raise PasskeyError("unknown", user=expected_user)
    user = row.user
    if row.retired_at is not None:
        raise PasskeyError("retired", user=user)
    if expected_user is not None and user.pk != expected_user.pk:
        raise PasskeyError("other_user", user=expected_user)
    if not user.is_active:
        raise PasskeyError("inactive", user=user)
    handle = parsed.response.user_handle
    if handle is not None and bytes_to_base64url(handle) != row.user_handle:
        raise PasskeyError("user_handle", user=user)
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=base64url_to_bytes(stored["challenge"]),
            expected_rp_id=rp_id(),
            expected_origin=origin(),
            credential_public_key=bytes(row.public_key),
            credential_current_sign_count=row.sign_count,
            require_user_verification=True,
        )
    except (WebAuthnException, ValueError, KeyError, TypeError) as error:
        reason = "counter" if _counter_went_back(credential, row.sign_count) else "invalid"
        raise PasskeyError(reason, user=user) from error
    moved = Passkey.objects.filter(pk=row.pk, retired_at__isnull=True, sign_count=row.sign_count).update(
        sign_count=verified.new_sign_count, last_used_at=timezone.now()
    )
    if moved != 1:  # another request used it first, or it was removed a moment ago
        raise PasskeyError("counter", user=user)
    row.sign_count = verified.new_sign_count
    return row


# --- removing a passkey ------------------------------------------------------------------------

def retire(passkey, by=None, reason="", send_email=True):
    """Remove a passkey: set `retired_at`, keep the row, write `passkey_removed` and (unless `send_email` is False) email the person.

    Returns True when the passkey was active. Does nothing, and returns False, for one that was already removed. `reason` is a short
    plain sentence for the audit log, for example "two-step reset".
    """
    if not passkey.retire():
        return False
    changes = {"name": passkey.name, **({"reason": reason} if reason else {})}
    audit.log("passkey_removed", passkey, summary=f"Passkey removed: {passkey.name}", actor=by or passkey.user, changes=changes)
    if send_email:
        _email(passkey.user, "A passkey was removed from your account", f'The passkey "{passkey.name}" was removed from your FCB Digital Campus account.')
    return True


def retire_all(user, reason="", by=None):
    """Remove every active passkey of `user` (a two-step reset does this). One email at the end. Returns how many were removed."""
    removed = [row for row in active_for(user) if retire(row, by=by, reason=reason, send_email=False)]
    if removed:
        names = ", ".join(row.name for row in removed)
        _email(user, "Your passkeys were removed", f"These passkeys were removed from your FCB Digital Campus account: {names}.")
    return len(removed)


def _email(user, subject, line):
    """Tell the person. Never contains a key or a credential. A mail problem never undoes the change."""
    queue_email(
        user.email,
        subject,
        (
            f"Hello {user.get_short_name()},\n\n{line}\n"
            "If this was not you, sign in, check My account, and contact the department office.\n"
            f"Office email: {settings.FCB['OFFICE_EMAIL']}\n"
        ),
        user=user,
    )
