from django.urls import path

from . import views, views_info

app_name = "website"

urlpatterns = [
    path("search/", views.search, name="search"),
    path("accessibility/", views_info.accessibility, name="accessibility"),
    path("sitemap/", views_info.sitemap, name="sitemap"),
    path("terms/", views_info.terms, name="terms"),
    path("copyright/", views_info.copyright_policy, name="copyright"),
]
