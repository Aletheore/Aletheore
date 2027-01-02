from django.urls import path

from . import views

urlpatterns = [
    path("health/", views.health),
    path("me/", views.me),
    path("items/", views.create_item),
    path("plain/", views.plain),
]
