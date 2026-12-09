from django.urls import path

from . import views

urlpatterns = [
    path("", views.test_list, name="test_list"),
    path("new/", views.test_builder, name="test_new"),
    path("<int:pk>/edit/", views.test_builder, name="test_edit"),
    path("<int:pk>/copy/", views.test_copy, name="test_copy"),
    path("<int:pk>/take/", views.test_take, name="test_take"),
    path("attempts/<int:pk>/", views.attempt_detail, name="attempt_detail"),
    path("attempts/<int:pk>/submit/", views.attempt_submit, name="attempt_submit"),
    path("registry/", views.registry, name="test_registry"),
    path("registry/export/", views.registry_export, name="test_registry_export"),
]
