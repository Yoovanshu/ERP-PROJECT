"""Forms for signing in, two-step codes, accounts and role management."""
from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.utils import timezone

from . import scopes, services
from .models import ApprovalStep, ModuleFlag, Role, RoleAssignment, User


class EmailLoginForm(AuthenticationForm):
    """Sign in with email and password. Emails are matched case-insensitively."""

    username = forms.EmailField(label="Email", widget=forms.EmailInput(attrs={"autocomplete": "email", "autofocus": True}))
    password = forms.CharField(label="Password", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))

    error_messages = {
        "invalid_login": "That email and password do not match an account. Check both and try again.",
        "inactive": "This account is switched off. Ask the department office to turn it back on.",
    }

    def clean_username(self):
        return self.cleaned_data["username"].strip().lower()


class TwoStepCodeForm(forms.Form):
    code = forms.CharField(
        label="Six-digit code",
        max_length=6,
        min_length=6,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "pattern": "[0-9]{6}", "autofocus": True}),
    )

    def clean_code(self):
        code = self.cleaned_data["code"].strip()
        if not code.isdigit():
            raise forms.ValidationError("Enter the six digits shown in your authenticator app.")
        return code


class AccountForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["first_name", "last_name", "phone"]
        labels = {"first_name": "First name", "last_name": "Last name", "phone": "Mobile number"}


def _check_scope(form, data):
    """Add the form error for a role limited to something that is not a real choice (no free text)."""
    role = data.get("role")
    if role is None or "scope_type" not in data:
        return
    problem = services.scope_problem(role.key, data.get("scope_type"), data.get("scope_id"), strict=True)
    if problem:
        form.add_error("scope_id" if data.get("scope_type", "none") != "none" else "scope_type", problem)


class InviteForm(forms.Form):
    """Office or admin: create an account (or find an existing one) and give it a role.

    Pass `actor` (the person signed in) so the role list holds only the roles that person may give.
    """

    email = forms.EmailField()
    first_name = forms.CharField(max_length=80)
    last_name = forms.CharField(max_length=80, required=False)
    role = forms.ModelChoiceField(queryset=Role.objects.all(), empty_label="Choose a role")
    scope_type = forms.ChoiceField(choices=RoleAssignment.SCOPE_CHOICES, initial="none", label="Limited to")
    scope_id = forms.CharField(required=False, label="Which one")
    send_email = forms.BooleanField(required=False, initial=True, label="Email a sign-in link now")

    def __init__(self, *args, actor=None, **kwargs):
        super().__init__(*args, **kwargs)
        if actor is not None:
            self.fields["role"].queryset = Role.objects.filter(key__in=services.grantable_roles(actor))

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()

    def clean(self):
        data = super().clean()
        if data.get("scope_type", "none") == "none":
            data["scope_id"] = ""
        _check_scope(self, data)
        return data


class RoleAssignmentForm(forms.ModelForm):
    """Add a role on a person's page. Pass `actor` and `target` so the list holds only the roles the actor may give to this person."""

    class Meta:
        model = RoleAssignment
        fields = ["role", "scope_type", "scope_id", "valid_from", "valid_until"]
        labels = {"scope_type": "Limited to", "scope_id": "Which one"}
        widgets = {
            "valid_from": forms.DateInput(attrs={"type": "date"}),
            "valid_until": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, actor=None, target=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["scope_id"].required = False
        self.fields["scope_id"].widget = forms.Select(choices=[("", "Not limited")] + self.all_scope_choices())
        if actor is not None:
            self.fields["role"].queryset = Role.objects.filter(key__in=services.grantable_roles(actor, target))

    @staticmethod
    def all_scope_choices():
        options = []
        for scope_type in scopes.available_types():
            label = dict(RoleAssignment.SCOPE_CHOICES).get(scope_type, scope_type)
            group = [(value, text) for value, text in scopes.choices(scope_type)]
            if group:
                options.append((label, group))
        return options

    def clean(self):
        data = super().clean()
        if data.get("scope_type") == "none":
            data["scope_id"] = ""
        _check_scope(self, data)
        return data


class OffboardForm(forms.Form):
    """A leaver: why, and from which day. An empty date means today. A date in the past is refused: the record says when it was done."""

    reason = forms.CharField(max_length=255, label="Reason", help_text="For example: left the department, contract ended. It is kept with the record.")
    leaving_on = forms.DateField(required=False, label="Leaving on", widget=forms.DateInput(attrs={"type": "date"}),
                                 help_text="Leave empty to do it now. A later day schedules it: the account is switched off on that day.")

    def clean_leaving_on(self):
        day = self.cleaned_data.get("leaving_on")
        if day and day < timezone.localdate():
            raise forms.ValidationError("Pick today or a later day. To record a leaving that already happened, leave the date empty.")
        return day


class ReactivateForm(forms.Form):
    """Switching a leaver on again: why. Old roles are not brought back."""

    reason = forms.CharField(max_length=255, label="Reason", help_text="For example: returned as a visiting teacher. It is kept with the record.")


class ModuleFlagForm(forms.ModelForm):
    class Meta:
        model = ModuleFlag
        fields = ["enabled"]


class ApprovalStepForm(forms.ModelForm):
    """A step of an approval chain. The super admin role is not offered: the platform admin never approves anything."""

    class Meta:
        model = ApprovalStep
        fields = ["order", "label", "role", "scope"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].queryset = Role.objects.exclude(key="super_admin")
