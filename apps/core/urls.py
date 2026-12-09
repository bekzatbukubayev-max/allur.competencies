from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("people/", views.people_list, name="people"),
    path("people/new/", views.person_form, name="person_new"),
    path("people/<int:pk>/", views.person_detail, name="person_detail"),
    path("people/<int:pk>/edit/", views.person_form, name="person_edit"),
    path("structure/", views.structure, name="structure"),
    path("structure/departments/new/", views.department_form, name="department_new"),
    path("structure/departments/<int:pk>/", views.department_form, name="department_edit"),
    path("structure/positions/new/", views.position_form, name="position_new"),
    path("structure/positions/<int:pk>/edit/", views.position_form, name="position_edit"),
]
