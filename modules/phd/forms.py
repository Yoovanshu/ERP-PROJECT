"""Forms for the doctoral programme."""
import datetime

from django import forms
from django.utils import timezone

from core import files

from .models import Milestone


class ReportForm(forms.Form):
    report = forms.FileField(label="The report (PDF)")
    summary = forms.CharField(required=False, max_length=1500, widget=forms.Textarea(attrs={"rows": 3}), label="A line or two for your supervisor")

    def clean_report(self):
        upload = self.cleaned_data.get("report")
        problem = files.upload_problem(upload, kinds=("pdf",), max_mb=15)
        if problem:
            raise forms.ValidationError(problem)
        return upload


class ScheduleForm(forms.Form):
    KINDS = [(k, label) for k, label in Milestone.KINDS if k not in ("coursework", "progress_report")]
    kind = forms.ChoiceField(choices=KINDS, label="What")
    day = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}), label="Date")
    time = forms.TimeField(widget=forms.TimeInput(attrs={"type": "time"}), initial=datetime.time(11, 0), label="Time")
    venue = forms.CharField(max_length=120, label="Where", initial="Committee Room, Department of Commerce")
    is_public = forms.BooleanField(required=False, label="Show on the website and post a notice",
                                   help_text="Pre-submission seminars are open to the public. A viva goes on the website only after the Dean approves the award.")

    def when(self):
        data = self.cleaned_data
        return timezone.make_aware(datetime.datetime.combine(data["day"], data["time"]))

    def clean(self):
        data = super().clean()
        if data.get("day") and data.get("time") and self.when() <= timezone.now():
            self.add_error("day", "Choose a date and time in the future.")
        return data


class CycleForm(forms.Form):
    due_on = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}), label="Due on")
    title = forms.CharField(required=False, max_length=200, label="Name", help_text='Optional, e.g. "Progress report, July to December 2026".')
