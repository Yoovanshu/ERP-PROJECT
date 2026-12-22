from django.urls import path

from . import views

app_name = "bookings"

urlpatterns = [
    path("portal/bookings/book/", views.book, name="book"),
    path("portal/bookings/mine/", views.mine, name="mine"),
    path("portal/bookings/approvals/", views.approvals_inbox, name="approvals"),
    path("portal/bookings/all/", views.office_list, name="office"),
    path("portal/bookings/bodies/", views.bodies, name="bodies"),
    path("portal/bookings/bodies/<uuid:pk>/", views.body_detail, name="body"),
    path("portal/bookings/<uuid:pk>/", views.detail, name="detail"),
    path("portal/bookings/<uuid:pk>/decide/", views.decide, name="decide"),
    path("student-life/", views.student_life, name="student_life"),
]
