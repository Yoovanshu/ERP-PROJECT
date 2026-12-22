from django.urls import path

from . import views

app_name = "timetable"

urlpatterns = [
    path("portal/timetable/", views.mine, name="mine"),
    path("portal/timetable/class/<uuid:pk>/", views.session_detail, name="session"),
    path("portal/timetable/extra/", views.extra_class, name="extra"),
    path("portal/timetable/versions/", views.versions, name="versions"),
    path("portal/timetable/versions/<uuid:pk>/", views.version, name="version"),
    path("portal/timetable/versions/<uuid:pk>/place/", views.entry_new, name="entry_new"),
    path("portal/timetable/versions/<uuid:pk>/entries/<uuid:entry_pk>/remove/", views.entry_remove, name="entry_remove"),
    path("portal/timetable/versions/<uuid:pk>/fill/", views.version_fill, name="version_fill"),
    path("portal/timetable/versions/<uuid:pk>/publish/", views.version_publish, name="version_publish"),
    path("timetable/", views.public, name="public"),
]
