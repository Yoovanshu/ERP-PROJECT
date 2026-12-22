import datetime

from django import forms
from django.utils import timezone

from core.files import upload_problem
from modules.spaces.models import FACILITIES

from .models import BookingRequest, StudentBody


class FindForm(forms.Form):
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    start = forms.TimeField(widget=forms.TimeInput(attrs={"type": "time"}), initial=datetime.time(17, 15))
    end = forms.TimeField(widget=forms.TimeInput(attrs={"type": "time"}), initial=datetime.time(19, 0))
    attendance = forms.IntegerField(min_value=1, max_value=500, initial=40, label="People expected")
    facilities = forms.MultipleChoiceField(choices=FACILITIES, required=False, widget=forms.CheckboxSelectMultiple, label="Must have")

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["end"] <= data["start"]:
            self.add_error("end", "The end time must be after the start time.")
        return data

    def window(self):
        tz = timezone.get_current_timezone()
        data = self.cleaned_data
        return (timezone.make_aware(datetime.datetime.combine(data["date"], data["start"]), tz),
                timezone.make_aware(datetime.datetime.combine(data["date"], data["end"]), tz))


class RequestForm(forms.Form):
    title = forms.CharField(max_length=160, label="What is it called?")
    kind = forms.ChoiceField(choices=BookingRequest.KINDS)
    body = forms.ModelChoiceField(queryset=StudentBody.objects.none(), required=False, label="Organised by", empty_label="Myself (faculty)")
    description = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}), label="A line or two for the approvers")
    equipment = forms.MultipleChoiceField(choices=BookingRequest.EQUIPMENT, required=False, widget=forms.CheckboxSelectMultiple)
    guests = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}), label="External guests",
                             help_text="One per line: name, organisation.")
    public_listing = forms.BooleanField(required=False, label="Show it on the public events list once approved")

    def __init__(self, *args, bodies=None, faculty=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["body"].queryset = bodies if bodies is not None else StudentBody.objects.none()
        self.fields["body"].required = not faculty
        if not faculty:
            self.fields["body"].empty_label = None

    def guest_rows(self):
        rows = []
        for line in self.cleaned_data.get("guests", "").splitlines():
            name, _, org = line.partition(",")
            if name.strip():
                rows.append({"name": name.strip(), "organisation": org.strip()})
        return rows


class BodyForm(forms.ModelForm):
    class Meta:
        model = StudentBody
        fields = ["name", "kind", "programmes", "faculty_advisor", "description", "email", "website", "tone", "is_public"]
        widgets = {"programmes": forms.CheckboxSelectMultiple, "description": forms.Textarea(attrs={"rows": 3})}


class ReportForm(forms.Form):
    attendance = forms.IntegerField(min_value=0, label="How many came?")
    summary = forms.CharField(widget=forms.Textarea(attrs={"rows": 4}), label="What happened")
    photos = forms.FileField(required=False, label="A photo (optional)")

    def clean_photos(self):
        upload = self.cleaned_data.get("photos")
        problem = upload_problem(upload, kinds=("image",))
        if problem:
            raise forms.ValidationError(problem)
        return upload
