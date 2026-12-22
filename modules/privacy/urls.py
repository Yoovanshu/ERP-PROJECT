from django.urls import path

from . import views, views_guardian, views_officer

app_name = "privacy"

urlpatterns = [
    # Public: the current privacy notice.
    path("privacy/", views.public_notice, name="notice"),
    # Everyone who signs in.
    path("portal/privacy/notice/", views.acknowledge, name="acknowledge"),
    path("portal/my-data/", views.my_data, name="my_data"),
    path("portal/my-data/download/", views.download, name="download"),
    path("portal/my-data/consent/", views.consent, name="consent"),
    path("portal/my-data/ask/", views.ask, name="ask"),
    path("portal/my-data/nominee/", views.nominee, name="nominee"),
    # The data protection officer.
    path("portal/privacy/requests/", views_officer.queue, name="queue"),
    path("portal/privacy/requests/<uuid:pk>/", views_officer.request_detail, name="request_detail"),
    path("portal/privacy/notices/new/", views_officer.publish_notice, name="publish"),
    path("portal/privacy/minors/", views_officer.student_minors, name="minors"),
    # Office staff: a guardian's consent for a student under 18.
    path("portal/privacy/students/<uuid:pk>/guardian/", views_guardian.guardian, name="guardian"),
]
