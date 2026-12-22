from django.urls import path

from . import views

app_name = "placements"

urlpatterns = [
    path("placements/", views.public, name="public"),
    path("portal/placements/", views.office, name="office"),
    path("portal/placements/new/", views.season, name="new"),
    path("portal/placements/<uuid:pk>/", views.season, name="season"),
]
