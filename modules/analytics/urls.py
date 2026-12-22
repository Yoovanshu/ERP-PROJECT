from django.urls import path

from . import views

app_name = "analytics"

urlpatterns = [
    path("portal/analytics/", views.dashboard, name="dashboard"),
    path("portal/analytics/programmes/", views.programmes, name="programmes"),
    path("portal/analytics/my-programmes/", views.my_programmes, name="my_programmes"),
    path("portal/analytics/reports/<slug:key>/", views.report, name="report"),
]
