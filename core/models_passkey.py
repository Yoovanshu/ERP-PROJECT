"""The passkey table. It lives in its own file to keep core/models.py short; core/models.py imports it, so Django finds it."""
from django.conf import settings
from django.db import models
from django.utils import timezone

from .models import UUIDModel


class Passkey(UUIDModel):
    """One passkey (a WebAuthn credential) that a person added to their account. Never deleted.

    "Remove" sets `retired_at`. A retired passkey never signs anyone in and is never offered to a browser, but the row stays, so the
    history of the account is complete. Only the PUBLIC key is stored: nothing here can sign in as the person. `credential_id` and
    `user_handle` are base64url text (the form browsers and the webauthn package use); `public_key` is the COSE key as bytes.
    `user_handle` is the same for every passkey of one person, and is opaque (it is not the email). `sign_count` is what the
    authenticator last reported; many phones always report 0, and core/passkeys.py accepts that.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="passkeys")
    credential_id = models.CharField(max_length=1400, unique=True)
    public_key = models.BinaryField()
    sign_count = models.PositiveBigIntegerField(default=0)
    transports = models.JSONField(default=list, blank=True)
    user_handle = models.CharField(max_length=128)
    name = models.CharField(max_length=60, help_text="The person's own label, for example My iPhone.")
    last_used_at = models.DateTimeField(null=True, blank=True)
    retired_at = models.DateTimeField(null=True, blank=True, help_text="Set by Remove. A retired passkey never verifies.")

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["user", "retired_at"])]

    def __str__(self):
        return f"{self.name} ({self.user})"

    @property
    def is_active(self):
        return self.retired_at is None

    def retire(self):
        """Mark this passkey as removed (now). Does nothing when it already is. Returns True when it changed."""
        if self.retired_at is not None:
            return False
        self.retired_at = timezone.now()
        self.save(update_fields=["retired_at", "updated_at"])
        return True
