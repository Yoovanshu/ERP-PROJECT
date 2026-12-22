from django.urls import path

from . import views, views_cards, views_verify

app_name = "services"

urlpatterns = [
    path("portal/services/", views.desk, name="desk"),
    path("portal/services/new/<slug:key>/", views.request_new, name="request_new"),
    path("portal/services/requests/<uuid:pk>/", views.request_detail, name="request"),
    path("portal/services/requests/<uuid:pk>/status/", views.request_status, name="request_status"),
    path("portal/services/my-id/", views.id_card, name="id_card"),
    path("portal/services/queue/", views.queue, name="queue"),
    path("portal/services/queue/<uuid:pk>/", views.office_request, name="office_request"),
    path("portal/services/queue/<uuid:pk>/decide/", views.decide, name="decide"),
    path("portal/services/students/<uuid:student_pk>/", views.student_requests, name="student_requests"),
    path("portal/services/cards/", views_cards.cards, name="cards"),
    path("portal/services/cards/status/", views_cards.sheets_status, name="sheets_status"),
    path("portal/services/types/", views.types, name="types"),
    path("portal/services/types/<uuid:pk>/", views.types, name="type_edit"),
    path("portal/services/templates/<uuid:pk>/", views.template_edit, name="template"),
    path("verify/", views_verify.verify, name="verify"),
    path("verify/<str:token>/", views_verify.verify_token, name="verify_token"),
]
