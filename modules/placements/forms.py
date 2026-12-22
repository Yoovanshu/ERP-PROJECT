"""The form the office fills in for one placement season."""
from django import forms

from .models import PlacementSeason
from .services import PlacementProblem, parse_sectors


class SeasonForm(forms.ModelForm):
    sectors_text = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 6}), label="Where students went",
                                   help_text="One sector per line with its share in percent, e.g. Consulting 24")
    recruiters_text = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 5}), label="Recruiters",
                                      help_text="One per line or separated by commas. Add a sector after a colon if you like: Acme Analytics: Analytics")

    class Meta:
        model = PlacementSeason
        fields = ["programme", "label", "eligible", "placed", "median_ctc", "average_ctc", "highest_ctc", "notes", "is_demo"]
        labels = {"label": "Season", "eligible": "Students who took part", "placed": "Students placed"}
        help_texts = {"label": 'For example "2025-26".', "notes": "Optional, shown under the figures, e.g. the date they were counted."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from modules.academics.models import Programme

        self.fields["programme"].queryset = Programme.objects.filter(level="pg").order_by("order")

    def clean_sectors_text(self):
        text = self.cleaned_data.get("sectors_text", "")
        try:
            parse_sectors(text)
        except PlacementProblem as exc:
            raise forms.ValidationError(str(exc))
        return text
