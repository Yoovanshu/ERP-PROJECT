"""Plugs the Service Desk into the portals: menu items, dashboard cards, quick-find and demo data."""
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from core.modules import FCBModule, NavItem, SearchResult, Widget, register
from core.permissions import is_office


def _open_count(user):
    from .models import ServiceRequest

    return ServiceRequest.objects.filter(status__in=("submitted", "in_review")).count() or None


def _is_student(user):
    return getattr(user, "student", None) is not None


def _student_card(request):
    from .models import ServiceRequest
    from .selectors import id_card_for

    student = getattr(request.user, "student", None)
    if student is None:
        return None
    rows = ServiceRequest.objects.filter(student=student).select_related("service_type").order_by("-created_at")[:3]
    return {"rows": rows, "id_doc": id_card_for(student), "student": student}


def _office_card(request):
    from .models import ServiceRequest
    from .selectors import office_stats

    oldest = (ServiceRequest.objects.filter(status__in=ServiceRequest.OPEN).select_related("service_type", "student")
              .order_by("due_on", "created_at")[:3])
    return {"stats": office_stats(), "oldest": oldest, "today": timezone.localdate()}


@register
class ServicesModule(FCBModule):
    key = "services"
    title = "Service Desk"
    description = "Bonafide, character and NOC letters, ID and library cards, with PDFs, serial numbers and QR verification."
    depends_on = ("core", "academics", "people", "profiles")

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def anonymise_personal_data(self, user, reason, by):
        """The generic way, then the card sheets that held this person's card: a sheet is one file of many people's cards, so it is sealed (nobody
        opens it) and the others on it are printed again from the cards page."""
        from . import sheets

        summary = super().anonymise_personal_data(user, reason, by)
        sealed = sheets.seal_sheets_of(user)
        if sealed:
            summary["services.CardSheet"] = sealed
        return summary

    def nav_items(self):
        return [
            NavItem("Documents", "services:desk", "file-badge", "student", order=300, section="Requests", visible=_is_student),
            NavItem("My ID card", "services:id_card", "id-card", "student", order=860, section="You", visible=_is_student),
            NavItem("Requests", "services:queue", "inbox", "office", order=300, section="Desk", badge=_open_count),
            NavItem("ID and library cards", "services:cards", "id-card", "office", order=320, section="Desk", roles=("office_staff",)),
            NavItem("Documents and letters", "services:types", "file-text", "office", order=730, section="Settings"),
        ]

    def widgets(self):
        return [
            Widget("services/widgets/student.html", "student", order=30, context=_student_card),
            Widget("services/widgets/office.html", "office", order=5, context=_office_card, span=2),
        ]

    def events_emitted(self):
        return ["service.requested", "service.approved", "document.issued"]

    def background_tasks(self):
        from .background import tasks

        return tasks()

    def portal_search(self, query, request):
        from .models import IssuedDocument, ServiceRequest

        rows = ServiceRequest.objects.select_related("service_type", "student")
        if is_office(request.user):
            rows = rows.filter(Q(ref_no__icontains=query) | Q(student__full_name__icontains=query))[:5]
            hits = [SearchResult(f"{r.ref_no} {r.service_type.name}", reverse("services:office_request", args=[r.pk]), "Request",
                                 f"{r.student.full_name}, {r.get_status_display().lower()}", r.service_type.tone) for r in rows]
            docs = IssuedDocument.objects.filter(serial_no__icontains=query).select_related("student")[:3] if "/" in query else []
            hits += [SearchResult(d.serial_no, reverse("services:verify_token", args=[d.verify_token]), "Document", d.student.full_name) for d in docs]
            return hits
        student = getattr(request.user, "student", None)
        if student is None:
            return []
        rows = rows.filter(student=student).filter(Q(ref_no__icontains=query) | Q(service_type__name__icontains=query))[:4]
        return [SearchResult(r.service_type.name, reverse("services:request", args=[r.pk]), "Request", r.get_status_display(), r.service_type.tone)
                for r in rows]

    def seed_reference(self):
        from .seed import seed_reference

        return seed_reference()

    def seed_demo(self, ctx):
        from .seed import seed_demo

        return seed_demo(ctx)

    # Reports (see modules/<key>/reports.py and core.modules.Kpi / Report)
    def kpis(self, request):
        from .reports import kpis

        return kpis(request)

    def reports(self):
        from .reports import reports

        return reports()
