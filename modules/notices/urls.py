from django.urls import path

from . import views

app_name = "notices"

urlpatterns = [
    path("notices/", views.public_list, name="list"),
    path("notices/<slug:slug>/", views.public_detail, name="detail"),
    path("portal/notices/", views.inbox, name="inbox"),
    path("portal/notices/new/", views.compose, name="compose"),
    path("portal/notices/manage/", views.manage, name="manage"),
    path("portal/notices/manage/<slug:slug>/", views.stats, name="stats"),
    path("portal/notices/<slug:slug>/", views.read, name="read"),
]
