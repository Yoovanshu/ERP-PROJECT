"""Core tables shared by every module: people who sign in, their roles, the audit
log, notifications, module switches and private files.
"""
import uuid

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.files.base import ContentFile
from django.db import models
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .audit_guard import AuditLogError, AuditQuerySet
from .fields import EncryptedCharField
from .storage import private_storage


class UUIDModel(models.Model):
    """Base for module tables: a random id (not guessable in URLs) plus timestamps."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra):
        if not email:
            raise ValueError("An email address is required.")
        user = self.model(email=self.normalize_email(email).lower(), **extra)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra):
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra)

    def create_superuser(self, email, password=None, **extra):
        extra["is_staff"] = True
        extra["is_superuser"] = True
        return self._create_user(email, password, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    """Anyone who signs in: students, faculty, office staff, the Dean.

    Email is the login. What a person can see is decided by RoleAssignment rows,
    not by fields on this table.
    """

    email = models.EmailField(unique=True)
    first_name = models.CharField(max_length=80)
    last_name = models.CharField(max_length=80, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(
        default=False,
        help_text="A Django flag that this project does not use to decide who may do anything. Access follows roles: "
                  "the website editor (/cms/) needs the website editor role.",
    )
    date_joined = models.DateTimeField(default=timezone.now)
    two_step_secret = EncryptedCharField(max_length=255, blank=True, help_text="The authenticator secret, stored encrypted (core/fields.py). Reads back as plain text.")
    two_step_enabled = models.BooleanField(default=False)
    two_step_last_counter = models.BigIntegerField(
        null=True, blank=True, help_text="The 30-second step of the last two-step code accepted. A code from this step or earlier is refused."
    )
    session_version = models.PositiveIntegerField(
        default=0, help_text="Raise it to sign this person out on every device (core.services.end_all_sessions)."
    )
    invite_version = models.PositiveIntegerField(
        default=0, help_text="Raised each time a sign-in link is sent, so only the newest link works (core.services.send_invite)."
    )

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["first_name"]

    class Meta:
        ordering = ["first_name", "last_name"]

    def __str__(self):
        return self.full_name or self.email

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def get_full_name(self):
        return self.full_name

    def get_short_name(self):
        return self.first_name or self.email

    def _get_session_auth_hash(self, secret=None):
        """Django's hook for the value that ties a session to this account (used for the current key and for fallback keys).

        It is the password hash by default, so a password change ends every other session. Here the session version is mixed in
        too, so raising it ends every session. At version 0 the plain Django value is kept, so sessions made before this
        field existed stay valid.
        """
        base = super()._get_session_auth_hash(secret=secret)
        if not self.session_version:
            return base
        return salted_hmac("core.User.session_version", f"{base}:{self.session_version}", secret=secret, algorithm="sha256").hexdigest()

    # --- roles --------------------------------------------------------------
    def _assignments(self):
        if not hasattr(self, "_role_cache"):
            today = timezone.localdate()
            rows = self.role_assignments.select_related("role").filter(
                models.Q(valid_from__isnull=True) | models.Q(valid_from__lte=today),
                models.Q(valid_until__isnull=True) | models.Q(valid_until__gte=today),
            )
            self._role_cache = list(rows)
        return self._role_cache

    @property
    def role_keys(self):
        keys = {a.role_id for a in self._assignments()}
        if self.is_superuser:
            keys.add("super_admin")
        return keys

    def has_role(self, *keys):
        """True if the person holds any of the given roles (any scope)."""
        return bool(self.role_keys.intersection(keys))

    def scope_ids(self, role_key, scope_type):
        """Ids of the objects a scoped role applies to, e.g. programmes a coordinator runs."""
        return {
            a.scope_id
            for a in self._assignments()
            if a.role_id == role_key and a.scope_type == scope_type and a.scope_id
        }

    def _unended_assignments(self):
        """Every assignment that has not ended: the ones valid today and the ones that start later. Judging a person's power over
        another account (`core.accounts.can_manage`) looks at these, so a role that begins tomorrow counts today."""
        if not hasattr(self, "_unended_cache"):
            today = timezone.localdate()
            self._unended_cache = list(self.role_assignments.filter(models.Q(valid_until__isnull=True) | models.Q(valid_until__gte=today)))
        return self._unended_cache

    def holds_or_will_hold(self, *keys):
        """True if the person holds any of the given roles today or has one of them that has not started yet. A role that has ended does not count."""
        held = {a.role_id for a in self._unended_assignments()}
        if self.is_superuser:
            held.add("super_admin")
        return bool(held.intersection(keys))

    def clear_role_cache(self):
        for name in ("_role_cache", "_unended_cache"):
            if hasattr(self, name):
                delattr(self, name)


class Role(models.Model):
    """A named job someone can hold. The list is created by the migration 0002."""

    key = models.SlugField(primary_key=True, max_length=40)
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class RoleAssignment(UUIDModel):
    """Gives a person a role, optionally limited to one programme, batch, body or hall."""

    SCOPE_CHOICES = [
        ("none", "Everywhere"),
        ("programme", "Programme"),
        ("batch", "Batch"),
        ("section", "Section"),
        ("student_body", "Student body"),
        ("venue", "Hall"),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="role_assignments")
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="assignments")
    scope_type = models.CharField(max_length=20, choices=SCOPE_CHOICES, default="none")
    scope_id = models.CharField(max_length=64, blank=True)
    valid_from = models.DateField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["role__name"]
        indexes = [models.Index(fields=["role", "scope_type", "scope_id"])]

    def __str__(self):
        scope = f" ({self.get_scope_type_display()})" if self.scope_type != "none" else ""
        return f"{self.user} as {self.role}{scope}"


from .models_accounts import AccountRequest, EmailChange, RecoveryCode, TwoStepReset  # noqa: E402,F401  (tables of core, kept in their own file)


class AuditEvent(models.Model):
    """Who did what, when. Also records every view of a restricted field and every opening of a private file.

    Append only. `save()` refuses to update a row that exists, `delete()` and the queryset's `update` and `delete` refuse, and on
    PostgreSQL a trigger (migration 0004) refuses an UPDATE, DELETE or TRUNCATE sent by anything at all. Each row also carries
    `prev_hash` and `hash` (see core/audit_hash.py), so a row changed or removed behind the application's back shows up in
    `manage.py verify_audit_log`.
    """

    ACTIONS = [
        ("create", "Created"),
        ("update", "Updated"),
        ("delete", "Deleted"),
        ("view_restricted", "Viewed restricted data"),
        ("login", "Signed in"),
        ("export", "Exported"),
        ("approve", "Approved"),
        ("reject", "Rejected"),
        ("publish", "Published"),
        ("issue", "Issued"),
        ("login_failed", "Sign-in failed"),
        ("logout", "Signed out"),
        ("locked", "Locked after failed attempts"),
        ("password_reset_requested", "Password reset requested"),
        ("password_changed", "Password changed"),
        ("sessions_ended", "Signed out everywhere"),
        ("two_step_failed", "Two-step code failed"),
        ("view_file", "Opened a private file"),
        ("demo_login", "Demo sign-in"),
        ("admin_change", "Changed in the maintainer admin"),
        ("cms_change", "Changed in the website editor"),
        ("role_granted", "Role given"),
        ("role_ended", "Role ended"),
        ("audit_check", "Audit log checked"),
        ("passkey_added", "Passkey added"),
        ("passkey_removed", "Passkey removed"),
        ("anonymise", "Personal data anonymised"),
        ("retention_review", "Retention review recorded"),
    ]
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=24, choices=ACTIONS)
    object_type = models.CharField(max_length=80, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    summary = models.CharField(max_length=255, blank=True)
    changes = models.JSONField(default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    at = models.DateTimeField(default=timezone.now, db_index=True)
    prev_hash = models.CharField(max_length=64, blank=True, default="", help_text="The hash of the event before this one (empty for the first).")
    hash = models.CharField(max_length=64, blank=True, default="", help_text="SHA-256 over this event and prev_hash. See core/audit_hash.py.")

    objects = AuditQuerySet.as_manager()

    class Meta:
        ordering = ["-at"]

    def __str__(self):
        return f"{self.at:%d %b %Y %H:%M} {self.actor} {self.get_action_display()} {self.summary}"

    def save(self, *args, **kwargs):
        """Add this event to the log, chained to the one before it. An event that already exists is never saved again."""
        if not self._state.adding:
            raise AuditLogError("An audit event cannot be changed once it is written.")
        if kwargs.get("force_update") or kwargs.get("update_fields"):
            raise AuditLogError("An audit event cannot be changed once it is written.")
        from django.db import transaction

        from . import audit

        kwargs["force_insert"] = True
        with transaction.atomic(using=kwargs.get("using")):
            audit.seal(self, using=kwargs.get("using"))
            super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AuditLogError("An audit event cannot be deleted.")


class Notification(UUIDModel):
    """An item in someone's portal inbox. Email copies are sent by core.notify."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=40, default="general")
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    link = models.CharField(max_length=300, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            # The unread count runs on every portal page, for every signed-in person: a small index of just the unread rows keeps it cheap
            # however many old, read notifications the table holds. The second index serves the inbox, newest first.
            models.Index(fields=["user"], condition=models.Q(read_at__isnull=True), name="core_notification_unread"),
            models.Index(fields=["user", "-created_at"], name="core_notification_inbox"),
        ]

    def __str__(self):
        return self.title


class ModuleFlag(models.Model):
    """Switch a module on or off from Settings. No row means the module is on."""

    key = models.SlugField(primary_key=True, max_length=40)
    enabled = models.BooleanField(default=True)
    settings = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f"{self.key}: {'on' if self.enabled else 'off'}"


def private_upload_path(instance, filename):
    """Where a NEW private upload is stored: year/month/random name. Nothing of the uploaded name is used except its real
    extension (from_upload passes `upload.<ext>` with the ext of the sniffed kind). Files stored earlier keep their names."""
    from .files import STORED_EXTENSIONS

    today = timezone.localdate()
    ext = filename.rpartition(".")[2].lower() if "." in filename else ""
    return f"{today:%Y/%m}/{uuid.uuid4().hex}.{ext if ext in STORED_EXTENSIONS else 'bin'}"


class StoredFile(UUIDModel):
    """A private upload (receipt, certificate, document). Only served after a permission check."""

    file = models.FileField(upload_to=private_upload_path, storage=private_storage)
    original_name = models.CharField(max_length=255)
    mime = models.CharField(max_length=120, blank=True)
    size = models.PositiveIntegerField(default=0)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="stored_files")
    restricted = models.BooleanField(default=False)

    def __str__(self):
        return self.original_name

    @classmethod
    def from_upload(cls, upload, owner=None, restricted=False):
        """Store an upload privately. The type comes from the file's own bytes, never from the browser; a photo is re-saved
        without its hidden metadata (GPS, camera details); the file lands under a random name and `original_name` keeps a
        cleaned copy of the name for display. Raises ValueError for a kind of file that is not accepted anywhere.
        Callers still check with core.files.upload_problem first, to show the person a readable reason."""
        from . import files

        found = files.sniff(upload)
        if not found.kind:
            raise ValueError(found.note or "This kind of file cannot be stored.")
        ext = files.FORMATS[found.kind][2]
        data = files.clean_image(upload, found.kind) if found.kind in ("jpeg", "png", "webp") else None
        obj = cls(
            original_name=files.clean_name(getattr(upload, "name", ""), ext),
            mime=found.mime,
            size=len(data) if data is not None else (getattr(upload, "size", 0) or 0),
            owner=owner,
            restricted=restricted,
        )
        obj.file.save(f"upload.{ext}", ContentFile(data) if data is not None else upload, save=False)
        obj.save()
        return obj

    @property
    def is_sealed(self):
        """True when the file was moved to the sealed folder because its person was anonymised (core/personal_files.py). Nobody opens it."""
        from .personal_files import is_sealed_name

        return is_sealed_name(self.file.name)

    def access_for(self, user):
        """Why `user` may open this file, or None if they may not: `files.OWNER` for the owner, else the `files.Grant` of the rule
        that allows them. Nobody else gets in: not the office, not the Dean, not the super admin, unless a module's rule says so
        (core/file_access.py). An inactive account never opens anything, and nobody opens a sealed file."""
        from . import files

        if not (user.is_authenticated and user.is_active) or self.is_sealed:
            return None
        if self.owner_id is not None and self.owner_id == user.id:
            return files.OWNER
        return files.grant(user, self)

    def can_view(self, user):
        """True if the owner, or a rule registered with `files.access_rule` allows `user`. See `access_for`."""
        return self.access_for(user) is not None


# --- Approval chains ------------------------------------------------------------
# Shared by every request that needs sign-off (documents, hall bookings, leave).
# The chain is data: the office edits steps in Settings, no code change needed.


class ApprovalPolicy(UUIDModel):
    """A named chain of approval steps, e.g. "Student event: advisor, then office"."""

    key = models.SlugField(unique=True, max_length=60)
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "approval policies"

    def __str__(self):
        return self.name


class ApprovalStep(UUIDModel):
    """One step of a chain. `scope` narrows who may act, e.g. the advisor of *this* body."""

    SCOPES = [
        ("any", "Anyone with the role"),
        ("programme", "Same programme as the request"),
        ("student_body", "Linked to the organising body"),
        ("venue", "Responsible for the hall"),
    ]
    policy = models.ForeignKey(ApprovalPolicy, on_delete=models.CASCADE, related_name="steps")
    order = models.PositiveSmallIntegerField(default=1)
    label = models.CharField(max_length=80, help_text='Shown to people, e.g. "Faculty advisor".')
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="+")
    scope = models.CharField(max_length=20, choices=SCOPES, default="any")

    class Meta:
        ordering = ["policy", "order"]
        unique_together = [("policy", "order")]

    def __str__(self):
        return f"{self.policy}: {self.order}. {self.label}"


class ApprovalAction(models.Model):
    """A decision taken on any approvable request (the full history of who decided what)."""

    DECISIONS = [("approve", "Approved"), ("reject", "Rejected"), ("return", "Sent back")]
    object_type = models.CharField(max_length=80)
    object_id = models.CharField(max_length=64)
    step_order = models.PositiveSmallIntegerField()
    step_label = models.CharField(max_length=80, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    decision = models.CharField(max_length=10, choices=DECISIONS)
    comment = models.TextField(blank=True)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["at"]
        indexes = [models.Index(fields=["object_type", "object_id"])]

    def __str__(self):
        return f"{self.get_decision_display()} by {self.actor} at step {self.step_order}"


class Sequence(models.Model):
    """Running numbers for reference codes (BK-2026-0042). Use core.refs.next_ref()."""

    key = models.CharField(primary_key=True, max_length=40)
    last = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"{self.key}: {self.last}"


from .models_passkey import Passkey  # noqa: E402,F401  the passkey table is in its own file
# The account life cycle tables (the queue of sign-in links, the record of who has left) are defined in their own file.
from .models_lifecycle import Invitation, Offboarding  # noqa: E402,F401  (imported so Django finds them as part of this app)
from .models_retention import RetentionReview  # noqa: E402,F401  (the dated list of records past their retention period)
from .models_outbox import JobLease, OutgoingEmail  # noqa: E402,F401  (the queue of emails and the jobs lease are in their own file)
