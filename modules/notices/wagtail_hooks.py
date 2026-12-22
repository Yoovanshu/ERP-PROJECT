"""Website editors can also write and edit notices with the full text editor in /cms/.

A notice made here is a PUBLIC WEBSITE notice and nothing else: the editor cannot choose an audience, make it portal-only, or set the
author or the delivery. The author is recorded when it is created (the signed-in editor), and the job that delivers notices names that
person in the audit log. The editor lists and opens only public notices, so a targeted portal message is never reachable here.
"""
from django.http import Http404
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import CopyView, CreateView, EditView, SnippetViewSet

from .models import Notice


class AuthorOnCreate:
    """Record the signed-in editor as the author when a notice is made, and keep it a public website notice."""

    def save_instance(self):
        notice = self.form.instance
        notice.author = self.request.user
        notice.is_public, notice.audience, notice.delivered_at = True, {}, None
        return super().save_instance()


class NoticeCreateView(AuthorOnCreate, CreateView):
    pass


class NoticeCopyView(AuthorOnCreate, CopyView):
    pass


class NoticeEditView(EditView):
    def get_object(self, queryset=None):
        notice = super().get_object(queryset)
        if not notice.is_public:
            raise Http404("This notice is not a website notice.")
        return notice


class NoticeViewSet(SnippetViewSet):
    model = Notice
    icon = "pick"
    menu_label = "Notices"
    list_display = ["title", "category", "is_public", "publish_at", "pinned"]
    list_filter = ["category", "is_public", "pinned"]
    search_fields = ["title", "summary"]
    # A notice written in the website editor is a public website notice. Who else receives it (`audience`), who wrote it and whether it
    # has been delivered are not for an editor to set: a targeted or signed-in-only message is sent from the portal (Notices, New notice).
    exclude_form_fields = ["audience", "is_public", "author", "delivered_at"]
    add_view_class = NoticeCreateView
    copy_view_class = NoticeCopyView
    edit_view_class = NoticeEditView

    def get_queryset(self, request):
        return Notice.objects.filter(is_public=True)


register_snippet(NoticeViewSet)
