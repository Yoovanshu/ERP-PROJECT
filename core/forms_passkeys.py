"""Forms for passkeys: confirming it is you, and naming a new passkey."""
from django import forms


class ReauthForm(forms.Form):
    """Confirm with the password, or with a current six-digit code. At least one is needed."""

    password = forms.CharField(
        label="Your password", required=False, strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password", "autofocus": True}),
    )
    code = forms.CharField(
        label="Or a current six-digit code", required=False, max_length=6,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "pattern": "[0-9]{6}"}),
    )

    def __init__(self, *args, two_step=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not two_step:
            del self.fields["code"]

    def clean(self):
        data = super().clean()
        if not data.get("password") and not data.get("code"):
            raise forms.ValidationError("Type your password, or a current code from your authenticator app.")
        return data


class PasskeyNameForm(forms.Form):
    """The person's own label for a passkey, for example My iPhone."""

    name = forms.CharField(label="Name this passkey", max_length=60, initial="My passkey",
                           widget=forms.TextInput(attrs={"autocomplete": "off"}))
