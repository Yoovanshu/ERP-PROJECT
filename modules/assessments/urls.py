from django.urls import path

from . import views

app_name = "assessments"

urlpatterns = [
    path("portal/marks/", views.mine, name="mine"),
    path("portal/marks/teaching/", views.teaching, name="teaching"),
    path("portal/marks/courses/", views.office, name="office"),
    path("portal/marks/courses/<uuid:pk>/", views.offering, name="offering"),
]
