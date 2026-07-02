from django.urls import path

from . import views

app_name = "ejada"

urlpatterns = [
    path("my/", views.my_plan_list, name="my_plan_list"),
    path("reviewer/", views.reviewer_list, name="reviewer_list"),
    path("reviewer/plans/<int:plan_id>/", views.reviewer_staff_plan, name="reviewer_staff_plan"),
    path("reviewer/<int:kr_id>/", views.reviewer_detail, name="reviewer_detail"),
    path("hou/<int:plan_id>/", views.hou_staff_plan_review, name="hou_staff_plan_review"),
    path("my/<int:plan_id>/", views.staff_plan_detail, name="staff_plan_detail"),
    path("my/<int:plan_id>/confirm/", views.staff_plan_confirm, name="staff_plan_confirm"),
    path(
        "my/<int:plan_id>/kr/<int:kr_id>/evidence/upload/",
        views.staff_plan_kr_upload_evidence,
        name="staff_plan_kr_upload_evidence",
    ),
    path(
        "my/<int:plan_id>/kr/<int:kr_id>/evidence/link/",
        views.staff_plan_kr_add_link,
        name="staff_plan_kr_add_link",
    ),
    path(
        "my/<int:plan_id>/kr/<int:kr_id>/submit/",
        views.staff_plan_kr_submit,
        name="staff_plan_kr_submit",
    ),
    path(
        "my/<int:plan_id>/kr/<int:kr_id>/assign-reviewer/",
        views.staff_plan_kr_assign_reviewer,
        name="staff_plan_kr_assign_reviewer",
    ),
    path("", views.cycle_list, name="cycle_list"),
    path("start-current/", views.cycle_start_current, name="cycle_start_current"),
    path("new/", views.cycle_create, name="cycle_create"),
    path("<int:pk>/", views.cycle_detail, name="cycle_detail"),
    path("<int:pk>/issue-objectives/", views.cycle_issue_objectives, name="cycle_issue_objectives"),
    path("<int:pk>/lock/", views.cycle_lock, name="cycle_lock"),
    path("<int:pk>/archive/", views.cycle_archive, name="cycle_archive"),
]
