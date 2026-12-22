from django import forms

from .models import FACILITIES, Blackout, Venue

BOOKERS = [("faculty", "Faculty"), ("office_bearer", "Student office bearers"), ("office_staff", "Office staff")]


class VenueForm(forms.ModelForm):
    facilities = forms.MultipleChoiceField(choices=FACILITIES, required=False, widget=forms.CheckboxSelectMultiple)
    bookable_by = forms.MultipleChoiceField(choices=BOOKERS, required=False, widget=forms.CheckboxSelectMultiple,
                                            help_text="Leave all unticked if only the office can book it.")

    class Meta:
        model = Venue
        fields = ["name", "building", "kind", "capacity", "floor", "facilities", "bookable_by", "min_notice_hours",
                  "max_duration_hours", "buffer_minutes", "notes", "order", "is_active"]
        labels = {"min_notice_hours": "Minimum notice (hours)", "max_duration_hours": "Longest booking (hours)",
                  "buffer_minutes": "Buffer before and after (minutes)", "is_active": "Available for use"}


class BlackoutForm(forms.ModelForm):
    class Meta:
        model = Blackout
        fields = ["venue", "starts_at", "ends_at", "reason"]
        widgets = {"starts_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
                   "ends_at": forms.DateTimeInput(attrs={"type": "datetime-local"})}
        labels = {"venue": "Hall (empty means every hall)"}

    def clean(self):
        data = super().clean()
        if data.get("starts_at") and data.get("ends_at") and data["ends_at"] <= data["starts_at"]:
            self.add_error("ends_at", "The end must be after the start.")
        return data
