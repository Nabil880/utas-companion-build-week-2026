from django.urls import path

from . import views

urlpatterns = [
    path("", views.course_audit_list, name="course_audit_list"),
    path("new/", views.course_audit_create, name="course_audit_create"),
    path("request/<int:pk>/", views.course_audit_detail, name="course_audit_detail"),
    path(
        "request/<int:pk>/ai-job/<int:job_id>/status/",
        views.course_audit_ai_job_status,
        name="course_audit_ai_job_status",
    ),
    path("request/<int:pk>/download-docx/", views.course_audit_download_docx, name="course_audit_download_docx"),
    path("from-task/<int:task_id>/", views.course_audit_from_task, name="course_audit_from_task"),
]
