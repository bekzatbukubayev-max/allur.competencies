from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="assistant"),
    path("competency-model/", views.gen_competency_model, name="assistant_competency_model"),
    path("test/", views.gen_test, name="assistant_test"),
    path("dev-plan/", views.gen_dev_plan, name="assistant_dev_plan"),
    path("drafts/<int:pk>/", views.draft_detail, name="assistant_draft"),
    path("drafts/<int:pk>/apply/", views.draft_apply, name="assistant_apply"),
]
