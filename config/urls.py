"""Top-level URLs.

Every module's urls.py is included automatically, in module order. Module URL
paths are written in full inside each module (portal pages start with
/portal/<module>/), so there is nothing to edit here when a module is added.
The Wagtail page tree comes last and catches everything else.
"""
from importlib import import_module
from importlib.util import find_spec

from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from wagtail import urls as wagtail_urls
from wagtail.admin import urls as wagtailadmin_urls
from wagtail.documents import urls as wagtaildocs_urls

from core.media import serve as serve_media

handler403 = "core.views.error_403"
handler404 = "core.views.error_404"
handler500 = "core.views.error_500"


def module_urls():
    patterns = []
    for app in settings.FCB_MODULES:
        if find_spec(f"{app}.urls") is not None:
            patterns.append(path("", include(import_module(f"{app}.urls"))))
    return patterns


urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("cms/", include(wagtailadmin_urls)),
    path("documents/", include(wagtaildocs_urls)),
    path("", include("core.urls")),
    path("", include("portals.urls")),
    *module_urls(),
]

if settings.DEBUG or getattr(settings, "SERVE_MEDIA", False):
    # No web server in front (the development server, and the Mac and Windows apps): the site serves /media/ itself. `core.media.serve` answers byte
    # ranges too, which Safari needs before it will play an uploaded video. With Docker, Caddy serves /media/ and does this by itself.
    urlpatterns += [path("media/<path:path>", serve_media, {"document_root": settings.MEDIA_ROOT})]

urlpatterns += [path("", include(wagtail_urls))]
