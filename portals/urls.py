from django.urls import path

from . import views

app_name = "portals"

urlpatterns = [
    path("portal/", views.home, name="home"),
    path("portal/student/", views.student, name="student"),
    path("portal/faculty/", views.faculty, name="faculty"),
    path("portal/office/", views.office, name="office"),
    path("portal/admin/", views.admin, name="admin"),
    path("portal/find/", views.find, name="find"),
]
