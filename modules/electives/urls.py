from django.urls import path

from . import views

app_name = "electives"

urlpatterns = [
    path("portal/electives/", views.mine, name="mine"),
    path("portal/electives/<uuid:pk>/rank/", views.rank, name="rank"),
    path("portal/electives/windows/", views.windows, name="windows"),
    path("portal/electives/windows/new/", views.window_form, name="window_new"),
    path("portal/electives/windows/<uuid:pk>/", views.window, name="window"),
    path("portal/electives/windows/<uuid:pk>/edit/", views.window_form, name="window_edit"),
]
