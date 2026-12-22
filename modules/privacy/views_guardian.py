"""Office staff record a parent's or guardian's consent for a student under 18.

The student cannot switch an optional purpose on alone. A parent or guardian signs a form at the office, the staff member looks at their documents
(never copies them) and records the consent here, with the guardian's name. The student can still withdraw any of it in My data.
"""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from core.permissions import portal_view
from modules.people.models import Student
from modules.people.rules import turns_18_on

from . import services
from .forms import GuardianForm


@portal_view("office", roles=("office_staff",))
def guardian(request, pk):
    """Record or withdraw a guardian's consent for one student. Only for a student who is under 18 and has an account."""
    student = get_object_or_404(Student.objects.select_related("programme", "batch", "user"), pk=pk)
    form = GuardianForm(request.POST or None)
    if request.method == "POST":
        try:
            if request.POST.get("action") == "withdraw":
                if student.user is None or services.withdraw_consent(student.user, request.POST.get("purpose", ""), by=request.user) is None:
                    raise services.PrivacyProblem("There is no consent in force for that purpose.")
                messages.success(request, "Withdrawn.")
            elif form.is_valid():
                made = services.record_guardian_consent(student, request.POST.getlist("purpose"), form.cleaned_data["guardian_name"], request.user)
                messages.success(request, f"Recorded {len(made)} consent(s). The student was told." if made else "Those consents were already recorded.")
            else:
                raise services.PrivacyProblem("Write the parent's or guardian's name.")
            return redirect("privacy:guardian", pk=student.pk)
        except services.PrivacyProblem as problem:
            messages.error(request, str(problem))
    rows = services.consent_rows(student.user) if student.user else []
    return render(request, "privacy/guardian.html", {"student": student, "form": form, "rows": rows, "turns": turns_18_on(student.date_of_birth),
                                                     "young": student.is_minor})
