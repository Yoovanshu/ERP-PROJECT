"""Forms for recovery codes, the two-step reset and the change of sign-in email (core/views_recovery.py, core/views_account_requests.py), and the password reset."""
from django import forms
from django.contrib.auth.forms import PasswordResetForm
from django.template import loader

from .outbox import queue_email


class OutboxPasswordResetForm(PasswordResetForm):
    """Django's password reset form, with the email put in the outbox (core/outbox.py) instead of being sent inside the request.

    Everything else is Django's own: which accounts get a link, the token, the subject and text templates. Only the last step differs."""

    def send_mail(self, subject_template_name, email_template_name, context, from_email, to_email, html_email_template_name=None):
        """Write the reset email to the outbox. Never raises: a mail server problem must not show the visitor an error or reveal anything."""
        subject = "".join(loader.render_to_string(subject_template_name, context).splitlines())
        body = loader.render_to_string(email_template_name, context)
        html = loader.render_to_string(html_email_template_name, context) if html_email_template_name else ""
        queue_email(to_email, subject, body, html, user=context.get("user"), sensitive=True)  # the link works once: the sent copy is replaced


class RecoveryCodeForm(forms.Form):
    """One recovery code, typed in any case, with or without the hyphen."""

    code = forms.CharField(
        label="Recovery code",
        max_length=24,
        widget=forms.TextInput(attrs={"autocomplete": "off", "autocapitalize": "none", "spellcheck": "false", "placeholder": "abcd-efgh", "autofocus": True}),
    )

    def clean_code(self):
        return self.cleaned_data["code"].strip()


class ReauthForm(forms.Form):
    """Type the password again, or a current two-step code, before making new recovery codes. One of the two is enough."""

    password = forms.CharField(label="Your password", required=False, strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))
    code = forms.CharField(
        label="Or a code from your authenticator app", required=False, max_length=6,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "pattern": "[0-9]{6}"}),
    )

    def clean(self):
        data = super().clean()
        if not data.get("password") and not (data.get("code") or "").strip():
            raise forms.ValidationError("Type your password, or the six-digit code from your authenticator app.")
        return data


class ReasonForm(forms.Form):
    """A written reason. Optional when a person asks for themselves; pass `required=True` when someone asks for another person."""

    reason = forms.CharField(label="Reason", required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, required=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reason"].required = required
        if required:
            self.fields["reason"].label = "Reason, and how you checked who this is"


class EmailChangeForm(forms.Form):
    """The new sign-in email, with a reason: optional for the person on My account, required (`reason_required=True`) for someone asking for another."""

    new_email = forms.EmailField(label="New sign-in email", widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    reason = forms.CharField(label="Why (optional)", required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, reason_required=False, **kwargs):
        super().__init__(*args, **kwargs)
        if reason_required:
            self.fields["reason"].required = True
            self.fields["reason"].label = "Reason, and how you checked who this is"
