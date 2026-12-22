from django.urls import path

from . import views

app_name = "academics"

urlpatterns = [
    path("programmes/", views.programmes, name="programmes"),
    path("programmes/<slug:code>/", views.programme_detail, name="programme"),
    path("portal/academics/subjects/", views.my_subjects, name="my_subjects"),
    path("portal/academics/teaching/", views.my_teaching, name="my_teaching"),
    path("portal/academics/structure/", views.structure, name="structure"),
    path("portal/academics/courses/", views.courses, name="courses"),
    path("portal/academics/courses/<uuid:pk>/", views.course_edit, name="course_edit"),
    path("portal/academics/classes/", views.offerings, name="offerings"),
    path("portal/academics/calendar/", views.calendar, name="calendar"),
    path("portal/academics/calendar/<uuid:pk>/", views.calendar, name="calendar_edit"),
]
