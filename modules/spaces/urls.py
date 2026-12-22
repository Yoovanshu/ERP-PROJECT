from django.urls import path

from . import views

app_name = "spaces"

urlpatterns = [
    path("portal/spaces/", views.halls, name="halls"),
    path("portal/spaces/new/", views.hall_edit, name="hall_new"),
    path("portal/spaces/<uuid:pk>/", views.hall_edit, name="hall_edit"),
    path("portal/spaces/blackouts/<uuid:pk>/end/", views.blackout_end, name="blackout_end"),
    path("campus/", views.campus, name="campus"),
    path("campus/board/", views.board, name="board"),
    path("campus/halls/", views.public_halls, name="public_halls"),
]
