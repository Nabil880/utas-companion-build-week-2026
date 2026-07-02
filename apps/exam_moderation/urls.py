from django.urls import path
from . import views
from .exam_forms_views import exam_moderation_exam_forms


urlpatterns = [
    path("", views.exam_moderation_list, name="exam_moderation_list"),
    path("history/", views.exam_moderation_history, name="exam_moderation_history"),
    path(
        "history/export-pdf/",
        views.exam_moderation_history_export_pdf,
        name="exam_moderation_history_export_pdf",
    ),
    path("new/", views.exam_moderation_new, name="exam_moderation_new"),
    path(
        "assign-moderators/",
        views.exam_moderation_assign_moderators,
        name="exam_moderation_assign_moderators",
    ),
    path("<int:pk>/edit/", views.exam_moderation_edit, name="exam_moderation_edit"),
    path(
        "<int:pk>/export/moderation-form-docx/",
        views.exam_moderation_moderation_form_docx_export,
        name="exam_moderation_moderation_form_docx_export",
    ),
    path(
        "<int:pk>/export/tos-docx/",
        views.exam_moderation_tos_docx_export,
        name="exam_moderation_tos_docx_export",
    ),
    path(
        "<int:pk>/final-export/",
        views.exam_moderation_final_export_page,
        name="exam_moderation_final_export_page",
    ),
    path(
        "<int:pk>/export/final-package/download/",
        views.exam_moderation_final_package_download,
        name="exam_moderation_final_package_download",
    ),
    path(
        "<int:pk>/export/exam-paper-signed-pdf/",
        views.exam_moderation_exam_paper_signed_pdf_export,
        name="exam_moderation_exam_paper_signed_pdf_export",
    ),
    path(
        "<int:pk>/export/exam-forms/",
        exam_moderation_exam_forms,
        name="exam_moderation_exam_forms",
    ),
    path("<int:pk>/sign-tos/", views.exam_moderation_sign_tos, name="exam_moderation_sign_tos"),
    path("<int:pk>/review/", views.exam_moderation_review, name="exam_moderation_review"),
    path(
        "<int:pk>/review/assign-deputy-pc/",
        views.exam_moderation_assign_deputy_pc,
        name="exam_moderation_assign_deputy_pc",
    ),
    path(
        "<int:pk>/review/sign-tos-pc/",
        views.exam_moderation_pc_sign_tos,
        name="exam_moderation_pc_sign_tos",
    ),
    path(
        "<int:pk>/review/sign-package-pc/",
        views.exam_moderation_pc_sign_package,
        name="exam_moderation_pc_sign_package",
    ),
    path(
        "<int:pk>/review/return/",
        views.exam_moderation_pc_return_for_correction,
        name="exam_moderation_pc_return_for_correction",
    ),
    path(
        "<int:pk>/review/step5/save/",
        views.exam_moderation_pc_step5_save,
        name="exam_moderation_pc_step5_save",
    ),
    path(
        "<int:pk>/review/step5/sign/",
        views.exam_moderation_pc_step5_sign,
        name="exam_moderation_pc_step5_sign",
    ),
    path(
        "<int:pk>/moderate/",
        views.exam_moderation_moderator_view,
        name="exam_moderation_moderator_view",
    ),
    path(
        "<int:pk>/moderate/step5/save/",
        views.exam_moderation_moderator_step5_save,
        name="exam_moderation_moderator_step5_save",
    ),
    path(
        "<int:pk>/moderate/step5/sign/",
        views.exam_moderation_moderator_step5_sign,
        name="exam_moderation_moderator_step5_sign",
    ),
    path(
        "<int:pk>/moderate/sign-package/",
        views.exam_moderation_moderator_sign_package,
        name="exam_moderation_moderator_sign_package",
    ),
    path(
        "<int:pk>/moderate/return/",
        views.exam_moderation_moderator_return_to_lecturer,
        name="exam_moderation_moderator_return_to_lecturer",
    ),
    path(
        "<int:pk>/package/unlock/",
        views.exam_moderation_package_unlock,
        name="exam_moderation_package_unlock",
    ),
    path(
        "<int:pk>/files/<str:file_kind>/unlock/",
        views.exam_moderation_exam_paper_unlock,
        name="exam_moderation_exam_paper_unlock",
    ),
    path(
        "<int:pk>/files/<str:file_kind>/handoff/<int:handoff_id>/pickup/",
        views.exam_moderation_key_handoff_pickup,
        name="exam_moderation_key_handoff_pickup",
    ),
    path(
        "<int:pk>/files/<str:file_kind>/view/",
        views.exam_moderation_submission_file_view,
        name="exam_moderation_submission_file_view",
    ),
    path(
        "<int:pk>/files/<str:file_kind>/download/",
        views.exam_moderation_submission_file_download,
        name="exam_moderation_submission_file_download",
    ),
    path("<int:pk>/delete/", views.exam_moderation_delete, name="exam_moderation_delete"),
]

