from django import forms

from .models import Batch, CalendarEvent, Course, Section


class CourseForm(forms.ModelForm):
    class Meta:
        model = Course
        fields = ["code", "title", "credits", "course_type", "specialisation", "syllabus_url"]


class BatchForm(forms.ModelForm):
    sections = forms.CharField(required=False, help_text='Section letters separated by commas, e.g. "A, B, C". Leave empty for one class.')

    class Meta:
        model = Batch
        fields = ["programme", "label", "intake_year", "expected_end_year"]


class CalendarEventForm(forms.ModelForm):
    class Meta:
        model = CalendarEvent
        fields = ["title", "kind", "starts_on", "ends_on", "programmes", "is_public"]
        widgets = {"starts_on": forms.DateInput(attrs={"type": "date"}), "ends_on": forms.DateInput(attrs={"type": "date"}),
                   "programmes": forms.CheckboxSelectMultiple}

    def clean(self):
        data = super().clean()
        if data.get("starts_on") and data.get("ends_on") and data["ends_on"] < data["starts_on"]:
            self.add_error("ends_on", "The end date must be on or after the start date.")
        return data
