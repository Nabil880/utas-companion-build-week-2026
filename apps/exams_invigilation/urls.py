from django.urls import path

from . import contact_settings_views, views

app_name = "exams_invigilation"

urlpatterns = [
    path("", views.module_home, name="home"),
    path("my-duties/", views.my_duties, name="my_duties"),
    path("cycles/", views.cycle_list, name="cycle_list"),
    path("cycles/new/", views.cycle_create, name="cycle_create"),
    path("cycles/<int:pk>/", views.cycle_detail, name="cycle_detail"),
    path("cycles/<int:pk>/upload/", views.cycle_upload_pdf, name="cycle_upload_pdf"),
    path("cycles/<int:pk>/extract/", views.cycle_run_extraction, name="cycle_run_extraction"),
    path("cycles/<int:pk>/extraction/", views.extraction_review, name="extraction_review"),
    path("cycles/<int:pk>/staff-matching/", views.staff_matching_review, name="staff_matching_review"),
    path("cycles/<int:pk>/staff-matching/confirm/", views.staff_matching_confirm, name="staff_matching_confirm"),
    path("cycles/<int:pk>/staff-matching/unresolved/", views.staff_matching_unresolved, name="staff_matching_unresolved"),
    path("cycles/<int:pk>/staff-matching/bulk-confirm/", views.staff_matching_bulk_confirm, name="staff_matching_bulk_confirm"),
    path("staff-aliases/", views.staff_alias_list, name="staff_alias_list"),
    path("staff-aliases/<int:pk>/disable/", views.staff_alias_disable, name="staff_alias_disable"),
    path("staff-aliases/<int:pk>/enable/", views.staff_alias_enable, name="staff_alias_enable"),
    path("staff-aliases/<int:pk>/resolve-conflicted/", views.staff_alias_resolve_conflicted, name="staff_alias_resolve_conflicted"),
    path("staff-aliases/<int:pk>/notes/", views.staff_alias_update_notes, name="staff_alias_update_notes"),
    path("contact-settings/", contact_settings_views.exam_contact_settings_list, name="exam_contact_settings_list"),
    path("contact-settings/new/", contact_settings_views.exam_contact_settings_create, name="exam_contact_settings_create"),
    path("contact-settings/<int:pk>/edit/", contact_settings_views.exam_contact_settings_edit, name="exam_contact_settings_edit"),
    path("contact-settings/<int:pk>/archive/", contact_settings_views.exam_contact_settings_archive, name="exam_contact_settings_archive"),
    path("cycles/<int:pk>/staff-matching/apply-aliases/", views.staff_matching_apply_aliases, name="staff_matching_apply_aliases"),
    path(
        "cycles/<int:pk>/staff-name-correction-report/",
        views.cycle_staff_name_correction_report,
        name="cycle_staff_name_correction_report",
    ),
    path("cycles/<int:pk>/discard/", views.cycle_discard_confirm, name="cycle_discard_confirm"),
    path("cycles/<int:pk>/discard/confirm/", views.cycle_discard, name="cycle_discard"),
    path("cycles/<int:pk>/delete/", views.cycle_delete_confirm, name="cycle_delete_confirm"),
    path("cycles/<int:pk>/delete/confirm/", views.cycle_delete, name="cycle_delete"),
    path("cycles/<int:pk>/confirm/", views.cycle_confirm_extraction, name="cycle_confirm_extraction"),
    path("cycles/<int:pk>/publish/", views.cycle_publish, name="cycle_publish"),
    path("cycles/<int:pk>/duties/by-datetime/", views.duties_by_datetime, name="duties_by_datetime"),
    path("cycles/<int:pk>/duties/by-staff/", views.duties_by_staff, name="duties_by_staff"),
    path("cycles/<int:pk>/duties/by-course/", views.duties_by_course, name="duties_by_course"),
]
