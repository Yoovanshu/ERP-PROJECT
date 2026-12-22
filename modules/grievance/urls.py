from django.urls import path

from . import views

app_name = "grievance"

urlpatterns = [
    # Public: anyone can raise a grievance and follow it with the ticket number and access code.
    path("grievance/", views.public_form, name="public"),
    path("grievance/received/", views.received, name="received"),
    path("grievance/track/", views.track, name="track"),
    # Portal: the person who raised it, and the committee.
    path("portal/grievance/", views.mine, name="mine"),
    path("portal/grievance/new/", views.new, name="new"),
    path("portal/grievance/queue/", views.queue, name="queue"),
    path("portal/grievance/<uuid:pk>/", views.ticket, name="ticket"),
    # Research ethics.
    path("portal/grievance/ethics/", views.ethics, name="ethics"),
    path("portal/grievance/ethics/new/", views.ethics_new, name="ethics_new"),
    path("portal/grievance/ethics/review/", views.ethics_queue, name="ethics_queue"),
    path("portal/grievance/ethics/<uuid:pk>/", views.ethics_detail, name="ethics_detail"),
]
