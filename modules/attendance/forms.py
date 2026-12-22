from django import forms

from core.files import upload_problem

from .models import AttendancePolicy, LeaveRequest


class LeaveForm(forms.Form):
    kind = forms.ChoiceField(choices=LeaveRequest.KINDS, widget=forms.RadioSelect, label="Kind of leave")
    from_date = forms.DateField(label="From", widget=forms.DateInput(attrs={"type": "date"}))
    to_date = forms.DateField(label="To", widget=forms.DateInput(attrs={"type": "date"}))
    reason = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), max_length=600, label="Reason",
                             help_text="For duty leave, name the event and who asked you to go.")
    evidence = forms.FileField(required=False, label="Letter or certificate (PDF or photo)")

    def clean_evidence(self):
        upload = self.cleaned_data.get("evidence")
        problem = upload_problem(upload)
        if problem:
            raise forms.ValidationError(problem)
        return upload

    def clean(self):
        data = super().clean()
        if data.get("from_date") and data.get("to_date") and data["to_date"] < data["from_date"]:
            self.add_error("to_date", "The last day is before the first day.")
        return data


class CodeForm(forms.Form):
    code = forms.CharField(max_length=4, min_length=4, label="Class code",
                           widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "pattern": "[0-9]{4}",
                                                         "autofocus": True, "placeholder": "0000", "aria-label": "Class code"}))


class PolicyForm(forms.ModelForm):
    class Meta:
        model = AttendancePolicy
        fields = ["min_percent", "edit_window_hours", "reopen_hours"]
        labels = {"min_percent": "Minimum attendance (%)", "edit_window_hours": "Hours teachers can change a register",
                  "reopen_hours": "Hours a reopened register stays open for its teacher"}
