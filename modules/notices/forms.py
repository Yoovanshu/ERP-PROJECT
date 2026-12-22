from django import forms
from django.utils import timezone

from modules.academics.models import Batch, Programme, Section, TeachingGroup

from .models import Notice

ROLE_CHOICES = [("student", "All students"), ("faculty", "All faculty"), ("office_staff", "Office staff")]


class ComposeForm(forms.Form):
    title = forms.CharField(max_length=200)
    category = forms.ChoiceField(choices=Notice.CATEGORIES, initial="general")
    summary = forms.CharField(max_length=300, required=False, help_text="One or two sentences for lists and notifications.")
    body = forms.CharField(widget=forms.Textarea(attrs={"rows": 8}), required=False, label="Text",
                           help_text="Leave a blank line between paragraphs.")
    is_public = forms.BooleanField(required=False, label="Also show on the public website")
    programmes = forms.ModelMultipleChoiceField(Programme.objects.filter(is_active=True), required=False, widget=forms.CheckboxSelectMultiple)
    batches = forms.ModelMultipleChoiceField(Batch.objects.filter(status="active").select_related("programme"), required=False,
                                             widget=forms.CheckboxSelectMultiple)
    sections = forms.ModelMultipleChoiceField(Section.objects.filter(batch__status="active").select_related("batch__programme"), required=False,
                                              widget=forms.CheckboxSelectMultiple)
    groups = forms.ModelMultipleChoiceField(TeachingGroup.objects.none(), required=False, widget=forms.CheckboxSelectMultiple, label="My classes")
    roles = forms.MultipleChoiceField(choices=ROLE_CHOICES, required=False, widget=forms.CheckboxSelectMultiple, label="Everyone with a role")
    pinned = forms.BooleanField(required=False, label="Pin to the top")
    requires_ack = forms.BooleanField(required=False, label="Ask readers to confirm they have read it")
    link_url = forms.URLField(required=False, label="Link", help_text="Optional, e.g. the University portal.")
    link_label = forms.CharField(max_length=80, required=False, label="Link text")
    publish_at = forms.DateTimeField(required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local"}), label="Publish at",
                                     help_text="Leave empty to publish now.")
    expire_at = forms.DateTimeField(required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local"}), label="Take down at")

    def __init__(self, *args, groups=None, office=True, programmes=None, **kwargs):
        """`office`: office staff and the Dean choose any audience. Otherwise the person writes to their own classes (`groups`) and,
        for a programme coordinator, their programmes (`programmes`) with those programmes' batches and sections. Never the whole
        site, a role, or the public website."""
        super().__init__(*args, **kwargs)
        self.office = office
        if groups is not None:
            self.fields["groups"].queryset = groups
        if not office:
            for name in ("is_public", "roles", "pinned"):
                del self.fields[name]
            if programmes is not None and programmes.exists():
                self.fields["programmes"].queryset = programmes
                self.fields["batches"].queryset = Batch.objects.filter(status="active", programme__in=programmes).select_related("programme")
                self.fields["sections"].queryset = Section.objects.filter(batch__status="active", batch__programme__in=programmes).select_related("batch__programme")
            else:
                for name in ("programmes", "batches", "sections"):
                    del self.fields[name]
        if groups is None or not groups.exists():
            del self.fields["groups"]

    def audience(self):
        data = self.cleaned_data
        rule = {}
        for key in ("programmes", "batches", "sections", "groups"):
            if data.get(key):
                rule[key] = [str(obj.pk) for obj in data[key]]
        if data.get("roles"):
            rule["roles"] = list(data["roles"])
        return rule

    def clean(self):
        data = super().clean()
        if not self.office and not any(data.get(key) for key in ("groups", "programmes", "batches", "sections")):
            raise forms.ValidationError("Choose who it goes to: at least one of your classes or programmes.")
        publish, expire = data.get("publish_at") or timezone.now(), data.get("expire_at")
        if expire and expire <= publish:
            self.add_error("expire_at", "The notice must come down after it goes up.")
        return data
