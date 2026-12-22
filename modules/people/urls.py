from django.urls import path

from . import views, views_onboarding

app_name = "people"

urlpatterns = [
    path("people/", views.directory, name="directory"),
    path("people/<slug:slug>/", views.profile, name="profile"),
    path("portal/people/students/", views.students, name="students"),
    path("portal/people/students/import/", views_onboarding.import_students, name="import"),
    path("portal/people/students/invite/", views_onboarding.invite_batch, name="invite_batch"),
    path("portal/people/imports/<uuid:pk>/", views_onboarding.import_run, name="import_run"),
    path("portal/people/new-year/", views_onboarding.new_year, name="new_year"),
    path("portal/people/students/<uuid:pk>/", views.student_detail, name="student_detail"),
    path("portal/people/faculty/", views.faculty_list, name="faculty"),
    path("portal/people/faculty/import/", views_onboarding.import_faculty, name="import_faculty"),
    path("portal/people/faculty/<uuid:pk>/", views.faculty_edit, name="faculty_edit"),
    path("portal/people/staff/new/", views.staff_edit, name="staff_new"),
    path("portal/people/staff/<uuid:pk>/", views.staff_edit, name="staff_edit"),
    path("portal/people/my-profile/", views.my_profile, name="my_profile"),
]
