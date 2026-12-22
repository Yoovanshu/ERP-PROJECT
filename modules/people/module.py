"""Plugs People into the platform: the student master, faculty and staff records."""
from django.db.models import Q
from django.urls import reverse

from core.modules import FCBModule, NavItem, SearchResult, register
from core.permissions import is_office
from modules.academics.access import coordinator_programmes


@register
class PeopleModule(FCBModule):
    key = "people"
    title = "People"
    description = "Students, faculty and staff records; imports; the public faculty directory."
    depends_on = ("core", "academics")

    def nav_items(self):
        return [
            NavItem("Students", "people:students", "graduation-cap", "office", order=100, section="Records"),
            NavItem("Import students", "people:import", "upload", "office", order=110, section="Records", roles=("office_staff",)),
            NavItem("Import faculty", "people:import_faculty", "upload", "office", order=735, section="Settings", roles=("office_staff",)),
            NavItem("New academic year", "people:new_year", "calendar-check", "office", order=705, section="Settings", roles=("office_staff",)),
            NavItem("Students", "people:students", "graduation-cap", "faculty", order=540, section="Programme", roles=("programme_coordinator",)),
            NavItem("Faculty and staff", "people:faculty", "users-round", "office", order=120, section="Records"),
            NavItem("My public profile", "people:my_profile", "user-round", "faculty", order=880, section="You",
                    visible=lambda u: hasattr(u, "faculty")),
        ]

    def scheduled_jobs(self):
        from . import graduates

        return [graduates.run_job]  # tells graduates 14 days ahead, then switches their accounts off after the grace period

    def public_search(self, query):
        from .models import Faculty

        rows = Faculty.objects.filter(is_public=True).exclude(user__is_active=False).filter(Q(full_name__icontains=query) | Q(areas__icontains=query))[:6]
        return [SearchResult(f.display_name, f.get_absolute_url(), "Faculty", f.get_designation_display(), f.colour) for f in rows]

    def portal_search(self, query, request):
        from .models import Faculty, Student

        hits = []
        wanted = Q(full_name__icontains=query) | Q(du_enrolment_no__icontains=query)
        rows = None
        if is_office(request.user):
            rows = Student.objects.filter(wanted | Q(email__icontains=query))
        elif request.user.has_role("programme_coordinator"):  # a coordinator finds students of their own programmes, by name or number only
            rows = Student.objects.filter(wanted, programme_id__in=coordinator_programmes(request.user))
        if rows is not None:
            hits += [SearchResult(s.full_name, reverse("people:student_detail", args=[s.pk]), "Student", f"{s.programme.short_name} {s.batch.label}", s.programme.colour)
                     for s in rows.select_related("programme", "batch")[:6]]
        rows = Faculty.objects.filter(is_public=True, full_name__icontains=query).exclude(user__is_active=False)[:4]
        hits += [SearchResult(f.display_name, f.get_absolute_url(), "Faculty", f.get_designation_display(), f.colour) for f in rows]
        return hits

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def anonymise_personal_data(self, user, reason, by):
        """The generic way, then the directory records leave the public directory and stop being marked as the Dean (flags, not personal fields)."""
        from .models import Faculty, Staff

        summary = super().anonymise_personal_data(user, reason, by)
        Faculty.objects.filter(user=user).update(is_public=False, is_dean=False)
        Staff.objects.filter(user=user).update(is_public=False)
        return summary

    def seed_reference(self):
        from .seed import seed_reference

        return seed_reference()

    def seed_demo(self, ctx):
        from .seed import seed_demo

        return seed_demo(ctx)
