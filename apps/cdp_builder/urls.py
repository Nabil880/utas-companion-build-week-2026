from django.urls import path
from . import views

urlpatterns = [
    path("", views.cdp_list, name="cdp_list"),
    path("new/", views.cdp_new, name="cdp_new"),
    path("<int:pk>/edit/", views.cdp_edit, name="cdp_edit"),
    path("<int:pk>/sign-creator/", views.cdp_sign_creator, name="cdp_sign_creator"),
    path("<int:pk>/update-template/", views.cdp_update_template, name="cdp_update_template"),
    path("<int:pk>/ai-approval-review/status/<int:job_id>/", views.cdp_ai_approval_review_job_status, name="cdp_ai_approval_review_job_status"),
    path("<int:pk>/ai-approval-review/", views.cdp_ai_approval_review, name="cdp_ai_approval_review"),
    path("<int:pk>/ai-review/status/<int:job_id>/", views.cdp_ai_review_job_status, name="cdp_ai_review_job_status"),
    path("<int:pk>/ai-review/", views.cdp_ai_review, name="cdp_ai_review"),
    path("<int:pk>/preview/", views.cdp_preview, name="cdp_preview"),
    path("<int:pk>/delete/", views.cdp_delete, name="cdp_delete"),
    path("<int:pk>/request-signoff/", views.request_signoff, name="cdp_request_signoff"),
    path("<int:pk>/submit/", views.submit, name="cdp_submit"),
    path("<int:pk>/export-draft-json/", views.export_draft_json, name="cdp_export_draft_json"),
    path("<int:pk>/export-approved-json/", views.export_approved_json, name="cdp_export_approved_json"),
    path("<int:pk>/export-docx/", views.export_docx, name="cdp_export_docx"),
    path("<int:pk>/export-pdf/", views.export_pdf, name="cdp_export_pdf"),
    path("<int:pk>/clone/", views.cdp_clone, name="cdp_clone"),
]
