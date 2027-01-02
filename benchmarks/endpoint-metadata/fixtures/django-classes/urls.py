from django.urls import path
from . import views

urlpatterns = [
    path("items/", views.ItemListView.as_view()),
    path("public/", views.PublicView.as_view()),
    path("admin-items/", views.AdminView.as_view()),
]
