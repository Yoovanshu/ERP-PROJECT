from django.urls import path

from . import views

app_name = "attendance"

urlpatterns = [
    path("portal/attendance/", views.mine, name="mine"),
    path("portal/attendance/check-in/", views.check_in, name="check_in"),
    path("portal/attendance/leave/", views.leave, name="leave"),
    path("portal/attendance/teaching/", views.faculty, name="faculty"),
    path("portal/attendance/classes/<uuid:pk>/", views.register, name="register"),
    path("portal/attendance/classes/<uuid:pk>/code/", views.code, name="code"),
    path("portal/attendance/groups/<uuid:pk>/", views.group, name="group"),
    path("portal/attendance/programme/", views.programme, name="programme"),
    path("portal/attendance/leave/approvals/", views.leave_approvals, name="leave_approvals"),
    path("portal/attendance/leave/<uuid:pk>/decide/", views.leave_decide, name="leave_decide"),
    path("portal/attendance/office/", views.office, name="office"),
    path("portal/attendance/office/students/<uuid:student_pk>/", views.office_student, name="office_student"),
]
