from django.urls import path

from . import views

urlpatterns = [
    path("competencies/", views.competency_map, name="competency_map"),
    path("competencies/new/", views.competency_form, name="competency_new"),
    path("competencies/<int:pk>/", views.competency_form, name="competency_edit"),
    path("competencies/<int:pk>/material/", views.competency_material, name="competency_material"),
    path("matrix/", views.matrix, name="matrix"),
    path("matrix/positions/<int:pk>/", views.position_matrix, name="position_matrix"),
    path("people/<int:user_pk>/level/<int:comp_pk>/", views.set_level, name="set_level"),
    path("me/self-assess/<int:comp_pk>/", views.self_assess, name="self_assess"),
    path("promotions/", views.promotions, name="promotions"),
    path("promotions/new/<int:user_pk>/<int:comp_pk>/", views.promotion_new, name="promotion_new"),
    path("promotions/<int:pk>/decide/", views.promotion_decide, name="promotion_decide"),
    path("milestones/", views.milestones, name="milestones"),
    path("milestones/new/", views.milestone_form, name="milestone_new"),
    path("milestones/<int:pk>/", views.milestone_form, name="milestone_edit"),
    path("milestones/<int:pk>/status/", views.milestone_status, name="milestone_status"),
    path("escalations/", views.escalations, name="escalations"),
    path("escalations/recalc/", views.escalations_recalc, name="escalations_recalc"),
    path("escalations/<int:pk>/", views.escalation_action, name="escalation_action"),
    path("heatmap/", views.heatmap, name="heatmap"),
    path("ratings/", views.ratings, name="ratings"),
]
