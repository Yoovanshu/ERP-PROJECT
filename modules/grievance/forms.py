"""Forms for grievances and research ethics applications."""
from django import forms

from core import files

from .models import Grievance


def _upload(form, name, kinds=("pdf", "image"), max_mb=8):
    upload = form.cleaned_data.get(name)
    problem = files.upload_problem(upload, kinds=kinds, max_mb=max_mb)
    if problem:
        raise forms.ValidationError(problem)
    return upload


class GrievanceForm(forms.Form):
    category = forms.ChoiceField(choices=Grievance.CATEGORIES, widget=forms.RadioSelect, label="What is it about?")
    subject = forms.CharField(max_length=160, label="In one line")
    description = forms.CharField(max_length=6000, widget=forms.Textarea(attrs={"rows": 7}), label="What happened")
    attachment = forms.FileField(required=False, label="A photo or PDF, if it helps")
    anonymous = forms.BooleanField(required=False, label="Keep my name out of it")
    name = forms.CharField(max_length=120, required=False, label="Your name", widget=forms.TextInput(attrs={"autocomplete": "name"}))
    email = forms.EmailField(required=False, label="Email for replies", widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    # A trap for spam robots: hidden from people, so a filled value means a robot sent the form.
    website = forms.CharField(required=False, widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))

    def __init__(self, *args, signed_in=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.signed_in = signed_in
        if signed_in:
            del self.fields["name"], self.fields["email"], self.fields["website"]
            self.fields["anonymous"].label = "Hide my name from the committee"

    def clean_attachment(self):
        return _upload(self, "attachment")

    def clean(self):
        data = super().clean()
        if not self.signed_in and not data.get("anonymous") and not (data.get("name") or "").strip():
            self.add_error("name", "Add your name, or choose to stay anonymous.")
        return data

    @property
    def is_spam(self):
        return bool(self.cleaned_data.get("website"))


class TrackForm(forms.Form):
    ticket = forms.CharField(max_length=20, label="Ticket number", widget=forms.TextInput(attrs={"placeholder": "GR-2026-0012", "autocomplete": "off",
                                                                                                "spellcheck": "false"}))
    code = forms.CharField(max_length=12, label="Access code", widget=forms.TextInput(attrs={"placeholder": "10 letters and numbers", "autocomplete": "off",
                                                                                              "spellcheck": "false"}))


YES_NO = [("yes", "Yes"), ("no", "No")]


class EthicsForm(forms.Form):
    title = forms.CharField(max_length=250, label="Title of the study")
    summary = forms.CharField(max_length=5000, widget=forms.Textarea(attrs={"rows": 6}), label="What the study is about")
    human = forms.ChoiceField(choices=YES_NO, widget=forms.RadioSelect, initial="yes", label="Does it involve people as participants?")
    data_collection = forms.CharField(max_length=3000, widget=forms.Textarea(attrs={"rows": 4}), label="How you will collect and keep the data")
    supervisor = forms.ModelChoiceField(queryset=None, required=False, label="Supervisor", empty_label="No supervisor (my own study)")
    consent_form = forms.FileField(required=False, label="Consent form participants will sign (PDF)")
    instrument = forms.FileField(required=False, label="Questionnaire or interview guide (PDF)")

    def __init__(self, *args, resubmit=False, **kwargs):
        super().__init__(*args, **kwargs)
        from modules.people.models import Faculty

        self.fields["supervisor"].queryset = Faculty.objects.exclude(designation="guest").exclude(user__is_active=False).order_by("full_name")
        self.resubmit = resubmit
        if resubmit:
            for name in ("title", "human", "supervisor"):
                del self.fields[name]

    def clean_consent_form(self):
        return _upload(self, "consent_form", kinds=("pdf",))

    def clean_instrument(self):
        return _upload(self, "instrument", kinds=("pdf",))

    def clean(self):
        data = super().clean()
        if not self.resubmit and data.get("human") == "yes" and not data.get("consent_form"):
            self.add_error("consent_form", "Studies with participants need the consent form they will sign.")
        return data

    def uploads(self):
        return [self.cleaned_data.get("consent_form"), self.cleaned_data.get("instrument")]


class EthicsDecisionForm(forms.Form):
    DECISIONS = [("approved", "Clear it"), ("returned", "Send back for changes"), ("rejected", "Do not clear")]
    decision = forms.ChoiceField(choices=DECISIONS, widget=forms.RadioSelect, label="Decision")
    note = forms.CharField(required=False, max_length=3000, widget=forms.Textarea(attrs={"rows": 4}), label="Note to the applicant")

    def __init__(self, *args, choices=None, **kwargs):
        """`choices` limits the decisions this person may take: the committee can only send an application back, the Dean also clears it
        or does not clear it (and only after the committee has taken it up)."""
        super().__init__(*args, **kwargs)
        if choices is not None:
            self.fields["decision"].choices = choices
