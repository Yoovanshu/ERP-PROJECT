"""A software authenticator for tests: it makes real WebAuthn registration and sign-in answers with a real P-256 key.

The answers have the same shape that `ui/static/ui/js/passkeys.js` sends (base64url text), so they go through the real `webauthn`
package checks: challenge, origin, relying party id hash, user presence and verification, the sign count and the signature.

    key = SoftAuthenticator()
    credential = key.create(options)                 # options: the "options" dict from /accounts/passkeys/register/options/
    credential = key.get(options, counter=1)         # options: from the sign-in or two-step options endpoint
Every knob a test needs to break something is an argument: `origin`, `rp_id`, `verified` (the user verification flag), `challenge`.
"""
import hashlib
import json
import os

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url

ORIGIN = "http://localhost:8000"
RP_ID = "localhost"
UP, UV, AT = 0x01, 0x04, 0x40  # user present, user verified, attested credential data included


class SoftAuthenticator:
    """One credential on one pretend device. `handle` is the user handle the server gave it at registration."""

    def __init__(self, origin=ORIGIN, rp_id=RP_ID):
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = os.urandom(32)
        self.origin, self.rp_id = origin, rp_id
        self.handle = b""

    @property
    def id(self):
        return bytes_to_base64url(self.credential_id)

    def _cose_key(self):
        numbers = self.private_key.public_key().public_numbers()
        return cbor2.dumps({1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"), -3: numbers.y.to_bytes(32, "big")})

    def _client_data(self, kind, challenge, origin):
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin or self.origin, "crossOrigin": False}).encode()

    def create(self, options, origin=None, rp_id=None, verified=True, challenge=None, transports=("internal",)):
        """The browser's answer to navigator.credentials.create(options), as the JSON dict the page posts."""
        self.handle = base64url_to_bytes(options["user"]["id"])
        client_data = self._client_data("webauthn.create", challenge or options["challenge"], origin)
        flags = UP | AT | (UV if verified else 0)
        auth_data = (hashlib.sha256((rp_id or self.rp_id).encode()).digest() + bytes([flags]) + (0).to_bytes(4, "big") + bytes(16)
                     + len(self.credential_id).to_bytes(2, "big") + self.credential_id + self._cose_key())
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return {
            "id": self.id, "rawId": self.id, "type": "public-key", "authenticatorAttachment": "platform",
            "response": {"clientDataJSON": bytes_to_base64url(client_data), "attestationObject": bytes_to_base64url(attestation),
                         "transports": list(transports)},
        }

    def get(self, options, counter=1, origin=None, rp_id=None, verified=True, challenge=None, handle=True):
        """The browser's answer to navigator.credentials.get(options), signed with this credential's key."""
        client_data = self._client_data("webauthn.get", challenge or options["challenge"], origin)
        flags = UP | (UV if verified else 0)
        auth_data = hashlib.sha256((rp_id or self.rp_id).encode()).digest() + bytes([flags]) + counter.to_bytes(4, "big")
        signature = self.private_key.sign(auth_data + hashlib.sha256(client_data).digest(), ec.ECDSA(hashes.SHA256()))
        return {
            "id": self.id, "rawId": self.id, "type": "public-key", "authenticatorAttachment": "platform",
            "response": {"clientDataJSON": bytes_to_base64url(client_data), "authenticatorData": bytes_to_base64url(auth_data),
                         "signature": bytes_to_base64url(signature), "userHandle": bytes_to_base64url(self.handle) if handle and self.handle else None},
        }
