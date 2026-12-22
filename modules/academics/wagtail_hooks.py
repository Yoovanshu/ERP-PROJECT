"""Let website editors edit programme summaries and highlights from the website editor (/cms/).

An editor corrects the public text of a programme: the summary, the highlights, how to apply, and the links and email shown on its page. The
rest of a programme (its code, level, student type, length, colour, whether it is running or has a timetable) steers the rest of the site, so it
is not in the form, and a programme cannot be added here. Those are set where the office sets up academics.
"""
from wagtail.admin.panels import FieldPanel
from wagtail.permission_policies import ModelPermissionPolicy
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSet

from .models import Programme

PUBLIC_TEXT_FIELDS = ("summary", "highlights", "admission_route", "admission_url", "syllabus_url", "contact_email")


class ProgrammePermissionPolicy(ModelPermissionPolicy):
    """The usual Django permissions, except that nobody adds a programme from the website editor."""

    def user_has_permission(self, user, action):
        return action != "add" and super().user_has_permission(user, action)


class ProgrammeViewSet(SnippetViewSet):
    model = Programme
    icon = "list-ul"
    menu_label = "Programmes"
    list_display = ["short_name", "name", "colour", "is_active"]
    panels = [FieldPanel(name) for name in PUBLIC_TEXT_FIELDS]

    @property
    def permission_policy(self):
        return ProgrammePermissionPolicy(self.model)


register_snippet(ProgrammeViewSet)
