from django.urls import path

from . import views

urlpatterns = [
    path("", views.certificate_request_list, name="list"),
    path(
        "requests/new/<slug:cert_type_slug>/<slug:category_slug>/",
        views.certificate_request_create,
        name="create",
    ),
    path(
        "requests/new/<slug:cert_type_slug>/",
        views.certificate_create_pick_category,
        name="create_category",
    ),
    path("requests/new/", views.certificate_create_start, name="create_start"),
    path("requests/<int:pk>/", views.certificate_request_detail, name="detail"),
    path("requests/<int:pk>/edit/", views.certificate_request_edit, name="edit"),
    path("requests/<int:pk>/submit/", views.certificate_request_submit, name="submit"),
    path(
        "requests/<int:pk>/hou/approve/",
        views.certificate_request_hou_approve,
        name="hou_approve",
    ),
    path(
        "requests/<int:pk>/hou/return/",
        views.certificate_request_hou_return,
        name="hou_return",
    ),
    path(
        "requests/<int:pk>/hod/approve/",
        views.certificate_request_hod_approve,
        name="hod_approve",
    ),
    path(
        "requests/<int:pk>/hod/return/",
        views.certificate_request_hod_return,
        name="hod_return",
    ),
    path(
        "requests/<int:pk>/docx/preview/generate/",
        views.certificate_generate_preview_docx,
        name="preview_docx_generate",
    ),
    path(
        "requests/<int:pk>/docx/preview/download/",
        views.certificate_download_preview_docx,
        name="preview_docx_download",
    ),
    path(
        "requests/<int:pk>/docx/final/generate/",
        views.certificate_generate_final_docx,
        name="final_docx_generate",
    ),
    path(
        "requests/<int:pk>/docx/final/download/",
        views.certificate_download_final_docx,
        name="final_docx_download",
    ),
]
