"""Plugs Academics into the platform: menus, scopes for roles, search, seeds."""
from django.urls import reverse

from core import scopes
from core.modules import FCBModule, NavItem, SearchResult, register


def _is_student(user):
    return hasattr(user, "student")


def _teaches(user):
    return hasattr(user, "faculty")


@register
class AcademicsModule(FCBModule):
    key = "academics"
    title = "Academics"
    description = "Academic years, terms, programmes, batches, sections, courses and teaching groups."
    depends_on = ("core",)

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def nav_items(self):
        return [
            NavItem("My subjects", "academics:my_subjects", "book-open", "student", order=20, visible=_is_student),
            NavItem("My teaching", "academics:my_teaching", "presentation", "faculty", order=20, visible=_teaches),
            NavItem("Academic structure", "academics:structure", "layers", "office", order=700, section="Settings"),
            NavItem("Course catalogue", "academics:courses", "library", "office", order=710, section="Settings"),
            NavItem("Classes this term", "academics:offerings", "presentation", "office", order=230, section="Teaching"),
            NavItem("Academic calendar", "academics:calendar", "calendar-days", "office", order=720, section="Settings"),
        ]

    def public_search(self, query):
        from .models import Course, Programme

        hits = [SearchResult(p.name, p.get_absolute_url(), "Programme", p.summary[:140], p.colour)
                for p in Programme.objects.filter(is_active=True, name__icontains=query)[:4]]
        from django.db.models import Q

        for c in Course.objects.filter(Q(title__icontains=query) | Q(code__iexact=query))[:6]:
            placement = c.placements.select_related("programme").first()
            url = placement.programme.get_absolute_url() + f"#{c.code}" if placement else "/programmes/"
            hits.append(SearchResult(f"{c.code} {c.title}", url, "Course", c.get_course_type_display(), placement.programme.colour if placement else "sky"))
        return hits

    def portal_search(self, query, request):
        from core.permissions import is_office

        from .models import Course

        if not is_office(request.user):  # the course catalogue is an office page: nobody else gets a link that would be refused
            return []
        rows = Course.objects.filter(code__icontains=query)[:4] if any(ch.isdigit() for ch in query) else Course.objects.filter(title__icontains=query)[:4]
        return [SearchResult(f"{c.code} {c.title}", reverse("academics:courses") + f"?q={c.code}", "Course", c.get_course_type_display()) for c in rows]

    def seed_reference(self):
        from .seed import seed_reference

        return seed_reference()

    def seed_demo(self, ctx):
        from .seed import seed_demo

        return seed_demo(ctx)


@scopes.provide("programme")
def programme_choices():
    from .models import Programme

    return [(str(p.id), p.short_name) for p in Programme.objects.filter(is_active=True)]


@scopes.provide("batch")
def batch_choices():
    from .models import Batch

    return [(str(b.id), str(b)) for b in Batch.objects.filter(status="active").select_related("programme")]


@scopes.provide("section")
def section_choices():
    from .models import Section

    return [(str(s.id), str(s)) for s in Section.objects.filter(batch__status="active").select_related("batch__programme")]
