from django.urls import path

from . import views, views_awards

app_name = "phd"

urlpatterns = [
    path("research/phd/", views.public, name="public"),
    path("research/phd/<uuid:pk>.ics", views.calendar_entry, name="calendar"),
    path("portal/phd/", views.mine, name="mine"),
    path("portal/phd/supervision/", views.supervision, name="supervision"),
    path("portal/phd/office/", views.office, name="office"),
    path("portal/phd/awards/", views_awards.award_list, name="awards"),
    path("portal/phd/awards/<uuid:pk>/decide/", views_awards.award_decide, name="award_decide"),
    path("portal/phd/scholars/<uuid:pk>/", views.scholar, name="scholar"),
]
