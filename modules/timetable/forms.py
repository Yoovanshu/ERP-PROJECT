from django import forms

from modules.academics.models import Programme, TeachingGroup
from modules.spaces.models import Venue

from . import rules
from .models import TimetableVersion


class VersionForm(forms.ModelForm):
    copy_from = forms.ModelChoiceField(queryset=TimetableVersion.objects.all(), required=False, empty_label="Start empty",
                                       label="Start from")

    programme = forms.ModelChoiceField(queryset=Programme.objects.filter(is_active=True), required=False, empty_label="Whole department", label="Programme",
                                       help_text="A programme coordinator builds a draft for one of their own programmes. Only office staff start a whole-department draft.")

    class Meta:
        model = TimetableVersion
        fields = ["label", "effective_from", "notes"]
        widgets = {"effective_from": forms.DateInput(attrs={"type": "date"}), "notes": forms.Textarea(attrs={"rows": 2})}
        labels = {"label": "Name", "effective_from": "Starts on"}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None and not rules.is_office_staff(user):  # a coordinator: only their own programmes, and a programme is required
            self.fields["programme"].queryset = Programme.objects.filter(pk__in=rules.coordinator_programmes(user))
            self.fields["programme"].required = True
            self.fields["programme"].empty_label = None


class EntryForm(forms.Form):
    group = forms.ModelChoiceField(queryset=TeachingGroup.objects.none(), label="Class")
    venue = forms.ModelChoiceField(queryset=Venue.objects.filter(is_active=True), required=False, label="Hall")
    force = forms.BooleanField(required=False, label="Place it anyway")

    def __init__(self, *args, groups=None, **kwargs):
        super().__init__(*args, **kwargs)
        if groups is not None:
            self.fields["group"].queryset = groups


class ExtraClassForm(forms.Form):
    group = forms.ModelChoiceField(queryset=TeachingGroup.objects.none(), label="Class")
    note = forms.CharField(required=False, max_length=160, label="Note for students")

    def __init__(self, *args, groups=None, **kwargs):
        super().__init__(*args, **kwargs)
        if groups is not None:
            self.fields["group"].queryset = groups
