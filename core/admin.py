"""Django admin (/django-admin/) for the platform maintainer. Staff use the portals instead.

The admin is deliberately narrow. Passwords, roles, two-step sign-in and the audit trail belong to the portal (Settings), where every
change is written to the audit log, so none of them can be changed here. Private content (files, notifications) is not listed at all.
Who may open this area at all is decided in `core/security.py`. Every add, change and delete made here is also written to the audit
log as an `admin_change` event (`core/admin_audit.py`): the mixin is on every class below, and `cover_registered_admins` adds it to
the classes other packages register (Django's Group, taggit's Tag) just before the admin's URLs are built.
"""
from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache

from . import audit_access, services
from .admin_audit import AuditedAdminMixin, cover_registered_admins
from .models import ApprovalAction, ApprovalPolicy, ApprovalStep, AuditEvent, ModuleFlag, Role, RoleAssignment, User


@never_cache
def sign_in_through_the_site(request, extra_context=None):
    """Replaces the admin's own sign-in page, so every sign-in goes through the site's sign-in (and its limits)."""
    if request.user.is_authenticated:  # signed in but not allowed here: refuse, do not bounce between the two pages
        raise PermissionDenied("This account cannot open the maintainer admin.")
    return redirect_to_login(request.GET.get("next") or "/django-admin/")


@never_cache
def change_password_on_the_site(request, extra_context=None):
    """The admin's "Change password" link opens the site's own page, so there is one place where passwords change."""
    return redirect("core:password_change")


admin.site.login = sign_in_through_the_site
admin.site.password_change = change_password_on_the_site


class ReadOnlyAdmin(AuditedAdminMixin, admin.ModelAdmin):
    """A table that can be looked at but never added to, changed or deleted from here."""

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class RoleAssignmentInline(admin.TabularInline):
    """Roles are shown, never edited here: they change through Settings, People (audit logged, with who may grant what)."""

    model = RoleAssignment
    extra = 0
    fields = ["role", "scope_type", "scope_id", "valid_from", "valid_until"]
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class NewAccountForm(forms.ModelForm):
    """Email and name only. The person chooses their own password from the invitation email."""

    class Meta:
        model = User
        fields = ["email", "first_name", "last_name"]

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = user.email.strip().lower()
        user.set_unusable_password()
        if commit:
            user.save()
        return user


class EditAccountForm(forms.ModelForm):
    """The editable details of an account. There is no password field at all."""

    class Meta:
        model = User
        fields = ["first_name", "last_name", "phone", "is_active"]


@admin.register(User)
class UserAdmin(AuditedAdminMixin, BaseUserAdmin):
    ordering = ["email"]
    list_display = ["email", "first_name", "last_name", "is_active", "is_staff", "two_step_enabled"]
    search_fields = ["email", "first_name", "last_name"]
    list_filter = ["is_active", "is_staff", "is_superuser", "two_step_enabled"]
    inlines = [RoleAssignmentInline]
    form = EditAccountForm
    add_form = NewAccountForm
    fieldsets = (
        (None, {"fields": ("email",)}),
        ("Name", {"fields": ("first_name", "last_name", "phone")}),
        ("Access", {"fields": ("is_active", "is_staff", "is_superuser", "two_step_enabled", "groups", "user_permissions")}),
        ("Dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = ((None, {"classes": ("wide",), "fields": ("email", "first_name", "last_name")}),)
    # Everything that decides what a person may do is read-only here. The email too: changing it would let someone reset the password of
    # an account they do not own, with no trace in the audit log. The two-step secret is not shown at all.
    readonly_fields = ["email", "is_staff", "is_superuser", "groups", "user_permissions", "two_step_enabled", "last_login", "date_joined"]

    def get_readonly_fields(self, request, obj=None):
        return self.readonly_fields if obj is not None else []

    def get_inline_instances(self, request, obj=None):
        return super().get_inline_instances(request, obj) if obj is not None else []  # a new account has no roles to show

    def get_urls(self):
        """The admin's "change password" address (`<id>/password/`) is removed: nobody sets another person's password here."""
        return [url for url in super().get_urls() if getattr(url, "name", "") != "auth_user_password_change"]

    def has_delete_permission(self, request, obj=None):
        return False  # an account is switched off (is_active), never deleted: the audit log and history point at it

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)  # the audit event is written by AuditedAdminMixin (log_addition, log_change)
        if not change:
            services.send_invite(obj)
            self.message_user(request, f"An invitation was emailed to {obj.email} so they can choose a password.")


class ApprovalStepInline(admin.TabularInline):
    """The steps of a chain, shown and never edited here: a chain changes through Settings, Approval chains, where only the Dean may change it, the
    change is audited with before and after, and the super admins are told."""

    model = ApprovalStep
    extra = 0
    fields = ["order", "label", "role", "scope"]
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ApprovalPolicy)
class ApprovalPolicyAdmin(ReadOnlyAdmin):
    """The approval chains, to look at. Who approves what is the Dean's decision (Settings, Approval chains); the maintainer account must not be able to
    swap an approver here, past the Dean's page and the notice the super admins get."""

    list_display = ["name", "key"]
    inlines = [ApprovalStepInline]


@admin.register(AuditEvent)
class AuditEventAdmin(ReadOnlyAdmin):
    list_display = ["at", "actor", "action", "object_type", "summary"]
    list_filter = ["action", "object_type"]
    search_fields = ["summary", "actor__email"]

    def get_queryset(self, request):
        return audit_access.visible_events(request.user, super().get_queryset(request))  # the same rows as the audit page, nothing more


@admin.register(ApprovalAction)
class ApprovalActionAdmin(ReadOnlyAdmin):
    list_display = ["at", "object_type", "step_label", "decision", "actor"]
    list_filter = ["decision", "object_type"]


@admin.register(Role)
class RoleAdmin(AuditedAdminMixin, admin.ModelAdmin):
    """Roles and module switches keep Django's default screens, with the audit mixin added."""


@admin.register(ModuleFlag)
class ModuleFlagAdmin(AuditedAdminMixin, admin.ModelAdmin):
    """See RoleAdmin."""


# StoredFile and Notification are not registered on purpose: they hold private uploads and personal messages.
admin.site.site_header = "FCB Digital Campus: maintainer admin"


def _urls_after_covering_every_admin(original=admin.site.get_urls):
    """The admin builds its URLs once every package has registered its models: that is the moment to make sure all of them are audited."""
    cover_registered_admins(admin.site)
    return original()


admin.site.get_urls = _urls_after_covering_every_admin
