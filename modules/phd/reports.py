"""What the doctoral programme adds to Reports: reports to sign off and overdue, and the scholars table."""
from django.urls import reverse

from core.modules import Kpi, Report


def kpis(request):
    from .services import office_stats

    s = office_stats()
    url = reverse("phd:office")
    return [
        Kpi("Doctoral programme", "Scholars", s["scholars"], f"{s['fellows']} with a fellowship", "lilac", url, order=70),
        Kpi("Doctoral programme", "Reports overdue", s["overdue"], f"{s['to_sign']} waiting for sign-off", "alert" if s["overdue"] else "neem",
            url, order=71, alert=True),
    ]


def _rows(request):
    from .services import next_milestone
    from .views import _scholars

    out = []
    for s in _scholars().order_by("student__full_name"):
        nxt = next_milestone(s)
        out.append([s.student.full_name, s.student.batch.label, s.get_stage_display(), s.research_area, s.tentative_title,
                    [v.faculty.display_name if v.faculty_id else v.external_name for v in s.supervisions.all()], s.get_fellowship_display(),
                    nxt.label if nxt else "", nxt.when if nxt else None])
    return out


def reports():
    return [Report("phd-scholars", "Doctoral scholars", "Every scholar with stage, supervisors and the next milestone.",
                   ("Scholar", "Batch", "Stage", "Area", "Tentative title", "Supervisors", "Fellowship", "Next", "Date"), _rows, "Doctoral programme")]
