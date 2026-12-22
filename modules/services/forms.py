"""Forms for the Service Desk. Request forms grow the extra questions a service type asks for,
so a new kind of letter never needs a code change."""
import re

from django import forms

from core.models import ApprovalPolicy

from . import access, letters
from .models import DocumentTemplate, ServiceType

QUESTION_TYPES = {"date": "date", "long": "long", "long text": "long"}


def question_key(label):
    """"Internship starts" -> "internship_starts" (the name used in letters: {{ details.internship_starts }})."""
    return re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")[:40] or "answer"


def parse_questions(text):
    """One question per line. Add "(date)" or "(long)" after the label for a date or a paragraph."""
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        kind = "text"
        match = re.search(r"\(([a-z ]+)\)\s*$", line, flags=re.I)
        if match and match.group(1).lower() in QUESTION_TYPES:
            kind = QUESTION_TYPES[match.group(1).lower()]
            line = line[: match.start()].strip()
        rows.append({"key": question_key(line), "label": line, "type": kind})
    return rows


def questions_as_text(rows):
    return "\n".join(r["label"] + ("" if r.get("type", "text") == "text" else f" ({r['type']})") for r in rows or [])


class RequestForm(forms.Form):
    purpose = forms.ChoiceField(choices=[], label="What is it for?")
    note = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}), label="Anything the office should know",
                           max_length=600)

    def __init__(self, *args, service_type=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.service_type = service_type
        purposes = service_type.purposes if service_type else []
        if purposes:
            self.fields["purpose"].choices = [("", "Choose")] + [(p, p) for p in purposes]
        else:
            self.fields["purpose"] = forms.CharField(max_length=160, label="What do you need it for?")
        for q in (service_type.questions if service_type else []) or []:
            if q.get("type") == "date":
                field = forms.DateField(label=q["label"], widget=forms.DateInput(attrs={"type": "date"}))
            elif q.get("type") == "long":
                field = forms.CharField(label=q["label"], max_length=1000, widget=forms.Textarea(attrs={"rows": 3}))
            else:
                field = forms.CharField(label=q["label"], max_length=200)
            self.fields[f"q_{q['key']}"] = field
        self.order_fields(["purpose"] + [f"q_{q['key']}" for q in (service_type.questions if service_type else []) or []] + ["note"])

    def question_fields(self):
        return [self[name] for name in self.fields if name.startswith("q_")]

    def details(self):
        """Answers to the extra questions, ready for a letter (dates written out in words)."""
        from .letters import long_date

        out = {}
        for name, value in self.cleaned_data.items():
            if name.startswith("q_"):
                out[name[2:]] = long_date(value) if hasattr(value, "isoformat") else value
        if self.cleaned_data.get("note"):
            out["note"] = self.cleaned_data["note"]
        return out


class ServiceTypeForm(forms.ModelForm):
    purposes_text = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}), label="Purposes",
                                    help_text="One per line. Leave empty to let students type their own.")
    questions_text = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}), label="Extra questions",
                                     help_text='One per line. Add "(date)" or "(long)" after a question for a date or a paragraph.')
    keys_text = forms.CharField(required=False, label="Profile answers that must be verified",
                                help_text="Question keys separated by commas, e.g. fathers_name, date_of_birth.")

    class Meta:
        model = ServiceType
        fields = ["name", "key", "description", "icon", "tone", "eligible_types", "template", "approval_policy", "target_days",
                  "auto_issue", "collect_in_person", "serial_prefix", "validity_days", "order", "is_active"]
        widgets = {"eligible_types": forms.CheckboxSelectMultiple}
        labels = {"key": "Short name for links", "approval_policy": "Approval chain", "template": "Letter template"}

    def __init__(self, *args, user=None, **kwargs):
        """`user` decides which fields can be changed (see access.py): office staff change everything except the approval chain and
        "issue at once"; the Dean changes only those two. A field the person may not change is shown but disabled, and a posted value
        for it is ignored. A new kind of request made by office staff starts with the one-step "certificate" chain and is never issued
        at once; the Dean changes that afterwards."""
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["purposes_text"].initial = "\n".join(self.instance.purposes or [])
            self.fields["questions_text"].initial = questions_as_text(self.instance.questions)
            self.fields["keys_text"].initial = ", ".join(self.instance.required_field_keys or [])
        self.user = user
        if user is not None:
            editable = access.editable_type_fields(user, self.fields)
            for name, field in self.fields.items():
                if name not in editable:
                    field.disabled = True
            if self.instance._state.adding and self.fields["approval_policy"].disabled:  # a UUID model has a pk before it is saved
                default = ApprovalPolicy.objects.filter(key="certificate").first()
                self.initial["approval_policy"] = default.pk if default else None
        self.fields["approval_policy"].help_text = "Only the Dean changes the approval chain."
        self.fields["auto_issue"].help_text = "Issue at once when the profile is verified, with no human step. Only the Dean changes this."

    def snapshot(self):
        """The current values of the simple fields as plain text, for the before and after of an audit entry."""
        values = {}
        for name in ("name", "key", "template", "approval_policy", "auto_issue", "collect_in_person", "serial_prefix", "validity_days",
                     "target_days", "is_active"):
            value = getattr(self.instance, name, None)
            values[name] = "" if value is None else str(value)
        values["purposes"] = "; ".join(self.instance.purposes or [])
        values["questions"] = "; ".join(q.get("label", "") for q in self.instance.questions or [])
        values["profile_answers"] = ", ".join(self.instance.required_field_keys or [])
        return values

    def save(self, commit=True):
        if not self.fields["purposes_text"].disabled:
            self.instance.purposes = [p.strip() for p in self.cleaned_data.get("purposes_text", "").splitlines() if p.strip()]
        if not self.fields["questions_text"].disabled:
            self.instance.questions = parse_questions(self.cleaned_data.get("questions_text", ""))
        if not self.fields["keys_text"].disabled:
            self.instance.required_field_keys = [k.strip() for k in self.cleaned_data.get("keys_text", "").split(",") if k.strip()]
        return super().save(commit)


class TemplateForm(forms.ModelForm):
    class Meta:
        model = DocumentTemplate
        fields = ["name", "page_size", "html", "css", "signatory_name", "signatory_designation", "is_active"]
        widgets = {"html": forms.Textarea(attrs={"rows": 16, "class": "mono", "spellcheck": "false"}),
                   "css": forms.Textarea(attrs={"rows": 4, "class": "mono", "spellcheck": "false"})}
        labels = {"html": "Letter text", "css": "Extra styling (optional)"}
        help_texts = {"html": "Type the letter. Words in double curly brackets are filled in for each student; the list is on the right. "
                              "Scripts, frames and the tags load, include and extends are not allowed.",
                      "signatory_name": "Leave empty to print only the designation."}

    def clean_html(self):
        """Refuse wording a letter may not contain (extra tags, scripts, frames, links out); see letters.py."""
        html = self.cleaned_data["html"]
        problems = letters.template_problems(html)
        if problems:
            raise forms.ValidationError(problems)
        return html

    def clean_css(self):
        css = self.cleaned_data.get("css", "")
        problems = letters.css_problems(css)
        if problems:
            raise forms.ValidationError(problems)
        return css
