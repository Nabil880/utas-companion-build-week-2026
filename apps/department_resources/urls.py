from django.urls import path

from . import views

app_name = "department_resources"

urlpatterns = [
    path("", views.resource_list, name="list"),
    path("manage/", views.manage_resources, name="manage"),
    path("sections/new/", views.section_create, name="section_create"),
    path("sections/<int:section_id>/edit/", views.section_edit, name="section_edit"),
    path(
        "sections/<int:section_id>/archive/",
        views.section_archive,
        name="section_archive",
    ),
    path("documents/upload/", views.document_upload, name="document_upload"),
    path(
        "documents/<int:document_id>/edit/",
        views.document_edit,
        name="document_edit",
    ),
    path(
        "documents/<int:document_id>/archive/",
        views.document_archive,
        name="document_archive",
    ),
    path(
        "documents/<int:document_id>/download/",
        views.document_download,
        name="document_download",
    ),
]

