"""Videos in the website editor (/cms/): the list of videos, and a warning when an uploaded video has no captions."""
from django.contrib import messages
from wagtail import hooks
from wagtail.admin.ui.tables import Column
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSet

from .media_models import VideoClip

NO_CAPTIONS = ("This uploaded video has no captions. Many people watch without sound, and deaf visitors cannot follow it. Add a captions file (a .vtt file) "
               "when you have one: open the video again, choose it under Captions file and save.")


class VideoClipViewSet(SnippetViewSet):
    model = VideoClip
    icon = "media"
    menu_label = "Videos"
    list_display = ["title", Column("kind_label", label="Kind"), Column("captions_note", label="Captions"), "updated_at"]
    search_fields = ["title"]


register_snippet(VideoClipViewSet)


def _warn_when_no_captions(request, instance):
    """Shown once after a save: an uploaded video without captions gets a warning (a link brings its own captions). Never blocks the save."""
    if isinstance(instance, VideoClip) and instance.file and not instance.captions:
        messages.warning(request, NO_CAPTIONS)


@hooks.register("after_create_snippet")
def after_create_snippet(request, instance):
    _warn_when_no_captions(request, instance)


@hooks.register("after_edit_snippet")
def after_edit_snippet(request, instance):
    _warn_when_no_captions(request, instance)
