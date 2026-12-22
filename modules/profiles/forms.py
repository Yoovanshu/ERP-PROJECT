from django import forms
from django.utils.text import slugify

from modules.academics.models import StudentType

from . import patterns, restricted
from .models import FormField, FormSchema, FormSection

TYPE_CHOICES = [("MBA", "MBA"), ("MCOM", "M.Com"), ("PHD", "PhD")]


class SchemaForm(forms.ModelForm):
    class Meta:
        model = FormSchema
        fields = ["name", "description", "audience_types", "audience_programmes", "consent_text"]
        widgets = {"audience_types": forms.CheckboxSelectMultiple, "audience_programmes": forms.CheckboxSelectMultiple,
                   "consent_text": forms.Textarea(attrs={"rows": 6}), "description": forms.Textarea(attrs={"rows": 2})}
        labels = {"audience_types": "Who fills it", "audience_programmes": "Only these programmes (optional)"}


class SectionForm(forms.ModelForm):
    class Meta:
        model = FormSection
        fields = ["title", "description"]


class FieldForm(forms.ModelForm):
    options_text = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}), label="Options",
                                   help_text="One per line. For a repeating table, these are the column names.")
    min_length = forms.IntegerField(required=False, min_value=0)
    max_length = forms.IntegerField(required=False, min_value=1)
    min_value = forms.FloatField(required=False, label="Smallest number")
    max_value = forms.FloatField(required=False, label="Largest number")
    pattern = forms.CharField(required=False, help_text="Advanced: a regular expression the answer must match.")
    show_if_field = forms.ChoiceField(required=False, label="Show only if", choices=[])
    show_if_equals = forms.CharField(required=False, label="equals")
    types = forms.MultipleChoiceField(choices=TYPE_CHOICES, required=False, widget=forms.CheckboxSelectMultiple,
                                      label="Who is asked", help_text="Leave empty to ask everyone this form is for.")

    class Meta:
        model = FormField
        fields = ["section", "label", "key", "field_type", "help_text", "placeholder", "required", "restricted", "lock_after_verify", "purpose"]

    def __init__(self, *args, schema=None, locked_key=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.schema = schema
        self.was_restricted = bool(not self.instance._state.adding and self.instance.restricted)  # a UUID model has a pk before it is saved
        self.fields["section"].queryset = schema.sections.all()
        self.fields["key"].required = False
        self.fields["key"].help_text = "Filled in from the label. It can no longer change once the form is published." if not locked_key else "Fixed: documents and exports use it."
        if locked_key:
            self.fields["key"].disabled = True
        others = [(f.key, f.label) for f in schema.fields() if f.pk != self.instance.pk and f.field_type in ("boolean", "choice", "multichoice")]
        self.fields["show_if_field"].choices = [("", "Always show")] + others
        f = self.instance
        if f.pk:
            self.fields["options_text"].initial = "\n".join(f.options or [])
            for key in ("min_length", "max_length", "pattern"):
                self.fields[key].initial = (f.validation or {}).get(key)
            self.fields["min_value"].initial = (f.validation or {}).get("min")
            self.fields["max_value"].initial = (f.validation or {}).get("max")
            self.fields["show_if_field"].initial = (f.visible_if or {}).get("field", "")
            self.fields["show_if_equals"].initial = (f.visible_if or {}).get("equals", "")
            self.fields["types"].initial = f.applies_to_types
        self.fields["purpose"].required = True

    def clean_restricted(self):
        """A designer may mark a question restricted, but may not un-restrict one that already has answers: those answers are encrypted
        and every look at them is recorded, and that protection must not be switched off by a form edit."""
        value = self.cleaned_data.get("restricted", False)
        if self.was_restricted and not value and restricted.field_has_answers(self.instance):
            raise forms.ValidationError("Students have already answered this question, so it stays restricted. "
                                        "Retire the question and add a new one if the answers should no longer be protected.")
        return value

    def clean_pattern(self):
        """The pattern must compile, stay short and not repeat a repeat (`patterns.pattern_problem`), so a bad one is refused here and never tried on an answer."""
        pattern = (self.cleaned_data.get("pattern") or "").strip()
        problem = patterns.pattern_problem(pattern) if pattern else ""
        if problem:
            raise forms.ValidationError(problem)
        return pattern

    def clean_key(self):
        key = self.cleaned_data.get("key") or slugify(self.cleaned_data.get("label", "")).replace("-", "_")
        if not key:
            raise forms.ValidationError("Give the question a label first.")
        clash = FormField.objects.filter(section__schema=self.schema, key=key).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("Another question on this form already uses this key.")
        return key

    def save(self, commit=True):
        field = super().save(commit=False)
        data = self.cleaned_data
        field.options = [line.strip() for line in data.get("options_text", "").splitlines() if line.strip()]
        rules = {k: data[k] for k in ("min_length", "max_length", "pattern") if data.get(k) not in (None, "")}
        if data.get("min_value") is not None:
            rules["min"] = data["min_value"]
        if data.get("max_value") is not None:
            rules["max"] = data["max_value"]
        field.validation = rules
        field.visible_if = {"field": data["show_if_field"], "equals": data["show_if_equals"]} if data.get("show_if_field") else {}
        field.applies_to_types = data.get("types") or []
        if not field.order:
            last = field.section.fields.order_by("-order").first()
            field.order = (last.order + 1) if last else 1
        if commit:
            field.save()
        return field


class ExportForm(forms.Form):
    include_restricted = forms.BooleanField(required=False, label="Include restricted answers",
                                            help_text="Office staff only. It is recorded with the students it covers, and every Dean is told.")
    reason = forms.CharField(required=False, max_length=restricted.MAX_REASON, label="Reason for taking restricted answers out",
                             widget=forms.Textarea(attrs={"rows": 2}), help_text="Needed when restricted answers are included. It is kept in the audit log.")
