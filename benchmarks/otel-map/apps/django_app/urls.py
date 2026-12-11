from django.urls import include, path, re_path

import views

api_patterns = [
    path("items", views.list_items),
    path("items/<int:item_id>", views.get_item),
]

urlpatterns = [
    path("", views.index),
    path("health", views.health),
    path("users/me", views.me),
    path("users/<int:user_id>", views.get_user),
    path("users/<str:user_id>/posts/<str:post_id>", views.user_post),
    path("files/<path:name>", views.get_file),
    path("orders", views.create_order),
    path("api/v1/", include(api_patterns)),
    re_path(r"^reports/(?P<year>[0-9]{4})/$", views.legacy_report),
]
