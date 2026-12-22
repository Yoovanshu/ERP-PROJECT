"""Fee and exam forms. Amounts and dates are entered by the office; students only add payment details."""
from django import forms
from django.utils import timezone

from core.files import upload_problem

from .models import ExamSession, FeeSchedule


class PaymentForm(forms.Form):
    amount = forms.DecimalField(min_value=0, max_digits=10, decimal_places=2, label="Amount paid (₹)")
    paid_on = forms.DateField(label="Paid on", widget=forms.DateInput(attrs={"type": "date"}))
    txn_ref = forms.CharField(max_length=80, label="Transaction reference", help_text="As printed on the University receipt.")
    receipt = forms.FileField(required=False, label="Receipt (PDF or photo)", help_text="Optional, but it makes the check quicker.")

    def clean_paid_on(self):
        day = self.cleaned_data["paid_on"]
        if day > timezone.localdate():
            raise forms.ValidationError("The date cannot be in the future.")
        return day

    def clean_receipt(self):
        upload = self.cleaned_data.get("receipt")
        problem = upload_problem(upload)
        if problem:
            raise forms.ValidationError(problem)
        return upload


class ScheduleForm(forms.ModelForm):
    class Meta:
        model = FeeSchedule
        fields = ["fee_head", "label", "programme", "batch", "term", "amount", "due_on", "payment_url", "note", "is_demo"]
        widgets = {"due_on": forms.DateInput(attrs={"type": "date"})}
        labels = {"fee_head": "Kind of fee", "label": "Name students see", "amount": "Amount (₹)", "is_demo": "Placeholder amount"}

    def clean(self):
        data = super().clean()
        batch, programme = data.get("batch"), data.get("programme")
        if batch and programme and batch.programme_id != programme.id:
            self.add_error("batch", "This batch belongs to another programme.")
        return data


class ExamSessionForm(forms.ModelForm):
    class Meta:
        model = ExamSession
        fields = ["term", "label", "form_due_on", "portal_url", "programmes", "is_open"]
        widgets = {"form_due_on": forms.DateInput(attrs={"type": "date"}), "programmes": forms.CheckboxSelectMultiple}
        labels = {"label": "Name", "form_due_on": "Last date for the form", "portal_url": "Link to the University notice or portal",
                  "is_open": "Open"}
