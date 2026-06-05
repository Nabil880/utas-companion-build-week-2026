from django.urls import path

from . import views

urlpatterns = [
    path("", views.manage_list, name="academic_operations_manage"),
    path("new/", views.task_create, name="academic_operations_create"),
    path(
        "templates/generate/",
        views.template_batch_generate,
        name="academic_operations_template_batch_generate",
    ),
    path("templates/new/", views.template_create, name="academic_operations_template_create"),
    path(
        "templates/<int:template_id>/deactivate/",
        views.template_deactivate,
        name="academic_operations_template_deactivate",
    ),
    path(
        "templates/<int:template_id>/edit/",
        views.template_edit,
        name="academic_operations_template_edit",
    ),
    path("templates/", views.template_list, name="academic_operations_template_list"),
    path("board/", views.staff_board, name="academic_operations_board"),
    path(
        "notifications/",
        views.notification_center,
        name="academic_operations_notifications",
    ),
    path(
        "tasks/<int:task_id>/",
        views.staff_task_detail,
        name="academic_operations_task_detail",
    ),
    path(
        "<int:task_id>/status/",
        views.task_change_status,
        name="academic_operations_change_status",
    ),
    path("<int:task_id>/edit/", views.task_edit, name="academic_operations_edit"),
    path(
        "<int:task_id>/deactivate/",
        views.task_deactivate,
        name="academic_operations_deactivate",
    ),
]
