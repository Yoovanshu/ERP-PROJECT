from django import forms

from modules.academics.models import Batch, Course, Programme

from . import rules
from .models import ElectiveWindow

ELECTIVE_TYPES = ("programme_elective", "open_elective", "dse", "ge", "sbc")


class WindowForm(forms.ModelForm):
    courses = forms.ModelMultipleChoiceField(queryset=Course.objects.filter(course_type__in=ELECTIVE_TYPES).order_by("code"),
                                             widget=forms.SelectMultiple(attrs={"size": 12}), label="Options",
                                             help_text="Hold Command (Mac) or Ctrl to choose several. Each becomes an option with the capacity below.")
    capacity = forms.IntegerField(min_value=1, max_value=300, initial=40, label="Seats per option")

    class Meta:
        model = ElectiveWindow
        fields = ["title", "term", "programme", "batches", "basket", "instructions", "opens_at", "closes_at",
                  "min_choices", "max_choices", "picks"]
        widgets = {"opens_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
                   "closes_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
                   "batches": forms.CheckboxSelectMultiple, "instructions": forms.Textarea(attrs={"rows": 3})}
        labels = {"min_choices": "Fewest choices a student must rank",
                  "max_choices": "Most choices a student may rank", "picks": "Electives each student gets"}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["batches"].queryset = Batch.objects.filter(status="active").select_related("programme")
        allowed = rules.limited_to_programmes(user) if user is not None else None
        if allowed is not None:  # a programme coordinator: their own programmes and the batches of those programmes, and a programme is required
            self.fields["programme"].queryset = Programme.objects.filter(pk__in=allowed)
            self.fields["programme"].required = True
            self.fields["programme"].empty_label = None
            self.fields["batches"].queryset = self.fields["batches"].queryset.filter(programme_id__in=allowed)
        if self.instance.pk:
            self.fields["courses"].initial = [o.offering.course_id for o in self.instance.options.select_related("offering")]
            first = self.instance.options.first()
            self.fields["capacity"].initial = first.capacity if first else 40

    def clean(self):
        data = super().clean()
        if data.get("opens_at") and data.get("closes_at") and data["closes_at"] <= data["opens_at"]:
            self.add_error("closes_at", "The window must close after it opens.")
        low, high, picks = data.get("min_choices"), data.get("max_choices"), data.get("picks")
        if low and high and low > high:
            self.add_error("max_choices", "Must be at least the fewest choices.")
        if picks and high and picks > high:
            self.add_error("picks", "A student cannot get more electives than they rank.")
        courses = data.get("courses")
        if courses is not None and picks and len(courses) < picks:
            self.add_error("courses", "Offer at least as many options as each student gets.")
        return data
