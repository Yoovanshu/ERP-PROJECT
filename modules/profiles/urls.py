from django.urls import path

from . import views, views_restricted

app_name = "profiles"

urlpatterns = [
    path("portal/profiles/", views.mine, name="mine"),
    path("portal/profiles/answer/", views.answer, name="answer"),
    path("portal/profiles/change/", views.change_request, name="change_request"),
    path("portal/profiles/forms/", views.forms_list, name="forms"),
    path("portal/profiles/forms/<uuid:pk>/", views.builder, name="builder"),
    path("portal/profiles/forms/<uuid:pk>/action/", views.schema_action, name="schema_action"),
    path("portal/profiles/forms/<uuid:pk>/preview/", views.preview, name="preview"),
    path("portal/profiles/forms/<uuid:pk>/question/", views.field_edit, name="field_new"),
    path("portal/profiles/forms/<uuid:pk>/question/<uuid:field_pk>/", views.field_edit, name="field_edit"),
    path("portal/profiles/verification/", views.verification, name="verification"),
    path("portal/profiles/verification/<uuid:pk>/", views.review, name="review"),
    path("portal/profiles/verification/<uuid:pk>/restricted/", views_restricted.reveal, name="reveal"),
    path("portal/profiles/students/<uuid:student_pk>/", views.review_student, name="review_student"),
    path("portal/profiles/changes/", views_restricted.changes, name="changes"),
    path("portal/profiles/changes/<uuid:pk>/restricted/", views_restricted.change_reveal, name="change_reveal"),
    path("portal/profiles/remind/", views.remind, name="remind"),
    path("portal/profiles/export/", views_restricted.export, name="export"),
]
