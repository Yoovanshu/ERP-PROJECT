from django.urls import path

from . import views, views_waivers

app_name = "fees"

urlpatterns = [
    path("portal/fees/", views.mine, name="mine"),
    path("portal/fees/<uuid:pk>/pay/", views.pay, name="pay"),
    path("portal/fees/exams/<uuid:pk>/", views.exam_flag, name="exam_flag"),
    path("portal/fees/office/", views.office, name="office"),
    path("portal/fees/office/proofs/", views.proofs, name="proofs"),
    path("portal/fees/office/new/", views.schedule_form, name="schedule_new"),
    path("portal/fees/office/<uuid:pk>/", views.schedule_detail, name="schedule"),
    path("portal/fees/office/<uuid:pk>/edit/", views.schedule_form, name="schedule_edit"),
    path("portal/fees/office/records/<uuid:pk>/", views.decide, name="decide"),
    path("portal/fees/office/waivers/", views_waivers.waiver_list, name="waivers"),
    path("portal/fees/office/waivers/<uuid:pk>/decide/", views_waivers.waiver_decide, name="waiver_decide"),
    path("portal/fees/office/students/<uuid:student_pk>/", views.student, name="student"),
    path("portal/fees/office/exams/", views.exams, name="exams"),
    path("portal/fees/office/exams/new/", views.session_form, name="session_new"),
    path("portal/fees/office/exams/<uuid:pk>/edit/", views.session_form, name="session_edit"),
    path("portal/fees/office/exams/rows/<uuid:pk>/", views.exam_toggle, name="exam_toggle"),
]
