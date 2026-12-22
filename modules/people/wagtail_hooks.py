"""Let website editors edit public people records from the website editor (/cms/)."""
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSet

from .models import Faculty, Staff


class FacultyViewSet(SnippetViewSet):
    model = Faculty
    icon = "user"
    menu_label = "Faculty"
    list_display = ["full_name", "designation", "role_note", "is_public"]
    list_filter = ["designation", "is_public"]
    search_fields = ["full_name", "role_note"]
    # A website editor changes what the public directory says, never which account a teacher record is linked to (that link grants
    # marks, attendance and notice powers), nor who is the Dean, nor the email (office staff keep directory emails in the portal,
    # where the email of a record linked to an account is read-only, so nobody can take over a login by editing it: `lock_email_when_linked`).
    exclude_form_fields = ["user", "is_dean", "email"]


class StaffViewSet(SnippetViewSet):
    model = Staff
    icon = "group"
    menu_label = "Staff"
    list_display = ["full_name", "designation", "employment"]
    exclude_form_fields = ["user", "email"]  # the account link and the email are managed in the portal, not in the website editor


register_snippet(FacultyViewSet)
register_snippet(StaffViewSet)
