from django.urls import path

from . import document_export_views as export_views
from . import final_presentation_views as final_views
from . import final_assessment_summary_views as assessment_summary_views
from . import interim_presentation_views as interim_views
from . import logbook_assessment_views as la_views
from . import report_review_views as report_views
from . import views

app_name = "final_year_projects"

urlpatterns = [
    path("", views.fyp_home, name="home"),
    path(
        "previous-projects/",
        views.fyp_previous_completed_projects,
        name="previous_completed_projects",
    ),
    path("cycles/new/", views.fyp_cycle_create, name="cycle_create"),
    path("cycles/<int:pk>/", views.fyp_cycle_detail, name="cycle_detail"),
    path("cycles/<int:pk>/assessment-plans/", views.fyp_cycle_assessment_plans, name="cycle_assessment_plans"),
    path("cycles/<int:pk>/exports/", views.fyp_cycle_exports, name="cycle_exports"),
    path("cycles/<int:pk>/monitoring/", views.fyp_cycle_monitoring, name="cycle_monitoring"),
    path("cycles/<int:pk>/delete/", views.fyp_cycle_delete, name="cycle_delete"),
    path("cycles/<int:pk>/purge/", views.fyp_cycle_purge, name="cycle_purge"),
    path("cycles/<int:pk>/archive/", views.fyp_cycle_archive, name="cycle_archive"),
    path(
        "cycles/<int:pk>/proposal-deadline/",
        views.fyp_cycle_proposal_deadline,
        name="cycle_proposal_deadline",
    ),
    path(
        "cycles/<int:pk>/hou-deadline/",
        views.fyp_cycle_hou_deadline,
        name="cycle_hou_deadline",
    ),
    path(
        "cycles/<int:cycle_pk>/specializations/<int:template_pk>/",
        views.fyp_specialization_dashboard,
        name="specialization_dashboard",
    ),
    path(
        "cycles/<int:cycle_pk>/specializations/<int:template_pk>/level-coordinators/",
        views.fyp_specialization_level_coordinators,
        name="specialization_level_coordinators",
    ),
    path(
        "cycles/<int:cycle_pk>/specializations/<int:template_pk>/supervisors/",
        views.fyp_specialization_supervisor_manage,
        name="specialization_supervisor_manage",
    ),
    path(
        "cycles/<int:cycle_pk>/specializations/<int:template_pk>/proposals/",
        views.fyp_specialization_proposals,
        name="specialization_proposals",
    ),
    path(
        "cycles/<int:cycle_pk>/specializations/<int:template_pk>/proposals/<int:proposal_pk>/",
        views.fyp_specialization_proposal_detail,
        name="specialization_proposal_detail",
    ),
    path(
        "cycles/<int:cycle_pk>/specializations/<int:template_pk>/proposals/<int:proposal_pk>/delete/",
        views.fyp_specialization_proposal_delete_empty,
        name="specialization_proposal_delete_empty",
    ),
    path(
        "cycles/<int:cycle_pk>/specializations/<int:template_pk>/workspaces/",
        views.fyp_specialization_workspaces,
        name="specialization_workspaces",
    ),
    path(
        "cycles/<int:cycle_pk>/specializations/<int:template_pk>/assessment-plan/",
        views.fyp_assessment_task_plan,
        name="assessment_task_plan",
    ),
    path(
        "workspaces/<int:workspace_pk>/",
        views.fyp_project_workspace_detail,
        name="project_workspace_detail",
    ),
    path(
        "workspaces/<int:workspace_pk>/logbook/new/",
        views.fyp_logbook_entry_create,
        name="logbook_entry_create",
    ),
    path(
        "logbook/<int:entry_pk>/",
        views.fyp_logbook_entry_detail,
        name="logbook_entry_detail",
    ),
    path(
        "logbook/<int:entry_pk>/edit/",
        views.fyp_logbook_entry_edit,
        name="logbook_entry_edit",
    ),
    path(
        "logbook/<int:entry_pk>/exports/project-group-logbook/",
        export_views.project_group_logbook_entry_docx_export,
        name="project_group_logbook_entry_docx_export",
    ),
    path(
        "workspaces/<int:workspace_pk>/supervisor-assessment/",
        views.fyp_supervisor_assessment_detail,
        name="supervisor_assessment_detail",
    ),
    path(
        "workspaces/<int:workspace_pk>/supervisor-assessment/edit/",
        views.fyp_supervisor_assessment_edit,
        name="supervisor_assessment_edit",
    ),
    path(
        "workspaces/<int:workspace_pk>/supervisor-assessment/finalize/",
        views.fyp_supervisor_assessment_finalize,
        name="supervisor_assessment_finalize",
    ),
    path(
        "workspaces/<int:workspace_pk>/exports/supervisor-mark-list/",
        export_views.supervisor_mark_list_docx_export,
        name="supervisor_mark_list_docx_export",
    ),
    path(
        "workspaces/<int:workspace_pk>/exports/interim-presentation-marks/",
        export_views.interim_presentation_marks_docx_export,
        name="interim_presentation_marks_docx_export",
    ),
    path(
        "workspaces/<int:workspace_pk>/exports/final-presentation-poster-marks/",
        export_views.final_presentation_poster_marks_docx_export,
        name="final_presentation_poster_marks_docx_export",
    ),
    path(
        "workspaces/<int:workspace_pk>/exports/report-review-committee-marks/",
        export_views.report_review_committee_marks_docx_export,
        name="report_review_committee_marks_docx_export",
    ),
    path(
        "workspaces/<int:workspace_pk>/exports/bulk-docx/",
        export_views.bulk_workspace_fyp_docx_export,
        name="bulk_workspace_fyp_docx_export",
    ),
    path(
        "cycles/<int:cycle_pk>/specializations/<int:template_pk>/interim-presentation/",
        interim_views.fyp_interim_presentation_setup,
        name="interim_presentation_setup",
    ),
    path(
        "cycles/<int:cycle_pk>/specializations/<int:template_pk>/interim-presentation/panels/new/",
        interim_views.fyp_interim_panel_create,
        name="interim_panel_create",
    ),
    path(
        "interim-presentation/panels/<int:panel_pk>/edit/",
        interim_views.fyp_interim_panel_edit,
        name="interim_panel_edit",
    ),
    path(
        "workspaces/<int:workspace_pk>/interim-presentation/",
        interim_views.fyp_interim_presentation_detail,
        name="interim_presentation_detail",
    ),
    path(
        "workspaces/<int:workspace_pk>/interim-presentation/assign/",
        interim_views.fyp_interim_assignment_create,
        name="interim_assignment_create",
    ),
    path(
        "interim-presentation/assignments/<int:assignment_pk>/",
        interim_views.fyp_interim_assignment_detail,
        name="interim_assignment_detail",
    ),
    path(
        "interim-presentation/assignments/<int:assignment_pk>/schedule/",
        interim_views.fyp_interim_assignment_schedule,
        name="interim_assignment_schedule",
    ),
    path(
        "interim-presentation/assignments/<int:assignment_pk>/issue-tasks/",
        interim_views.fyp_interim_issue_tasks,
        name="interim_issue_tasks",
    ),
    path(
        "interim-presentation/assignments/<int:assignment_pk>/finalize/",
        interim_views.fyp_interim_finalize_assignment,
        name="interim_finalize_assignment",
    ),
    path(
        "interim-presentation/submissions/<int:submission_pk>/edit/",
        interim_views.fyp_interim_submission_edit,
        name="interim_submission_edit",
    ),
    path(
        "cycles/<int:cycle_pk>/specializations/<int:template_pk>/final-presentation/",
        final_views.fyp_final_presentation_setup,
        name="final_presentation_setup",
    ),
    path(
        "cycles/<int:cycle_pk>/specializations/<int:template_pk>/final-presentation/panels/new/",
        final_views.fyp_final_panel_create,
        name="final_panel_create",
    ),
    path(
        "final-presentation/panels/<int:panel_pk>/edit/",
        final_views.fyp_final_panel_edit,
        name="final_panel_edit",
    ),
    path(
        "workspaces/<int:workspace_pk>/final-presentation/",
        final_views.fyp_final_presentation_detail,
        name="final_presentation_detail",
    ),
    path(
        "workspaces/<int:workspace_pk>/final-presentation/assign/",
        final_views.fyp_final_assignment_create,
        name="final_assignment_create",
    ),
    path(
        "final-presentation/assignments/<int:assignment_pk>/",
        final_views.fyp_final_assignment_detail,
        name="final_assignment_detail",
    ),
    path(
        "final-presentation/assignments/<int:assignment_pk>/schedule/",
        final_views.fyp_final_assignment_schedule,
        name="final_assignment_schedule",
    ),
    path(
        "final-presentation/assignments/<int:assignment_pk>/issue-tasks/",
        final_views.fyp_final_issue_tasks,
        name="final_issue_tasks",
    ),
    path(
        "final-presentation/assignments/<int:assignment_pk>/finalize/",
        final_views.fyp_final_finalize_assignment,
        name="final_finalize_assignment",
    ),
    path(
        "final-presentation/assignments/<int:assignment_pk>/external-member/",
        final_views.fyp_final_add_external_member,
        name="final_add_external_member",
    ),
    path(
        "final-presentation/external-members/<int:external_member_pk>/regenerate-link/",
        final_views.fyp_final_regenerate_external_link,
        name="final_regenerate_external_link",
    ),
    path(
        "final-presentation/external-members/<int:external_member_pk>/revoke-link/",
        final_views.fyp_final_revoke_external_link,
        name="final_revoke_external_link",
    ),
    path(
        "final-presentation/submissions/<int:submission_pk>/edit/",
        final_views.fyp_final_submission_edit,
        name="final_submission_edit",
    ),
    path(
        "external/final-presentation/<str:token>/",
        final_views.fyp_external_final_presentation,
        name="external_final_presentation",
    ),
    path(
        "workspaces/<int:workspace_pk>/logbook-assessment/",
        la_views.fyp_logbook_assessment_detail,
        name="logbook_assessment_detail",
    ),
    path(
        "workspaces/<int:workspace_pk>/logbook-assessment/edit/",
        la_views.fyp_logbook_assessment_edit,
        name="logbook_assessment_edit",
    ),
    path(
        "workspaces/<int:workspace_pk>/logbook-assessment/finalize/",
        la_views.fyp_logbook_assessment_finalize,
        name="logbook_assessment_finalize",
    ),
    path(
        "workspaces/<int:workspace_pk>/assessment-summary/",
        assessment_summary_views.fyp_final_assessment_summary,
        name="final_assessment_summary",
    ),
    path(
        "workspaces/<int:workspace_pk>/assessment-summary/refresh-record/",
        assessment_summary_views.fyp_final_assessment_record_refresh,
        name="final_assessment_record_refresh",
    ),
    path(
        "workspaces/<int:workspace_pk>/assessment-summary/lock-record/",
        assessment_summary_views.fyp_final_assessment_record_lock,
        name="final_assessment_record_lock",
    ),
    path(
        "workspaces/<int:workspace_pk>/report-review/",
        report_views.fyp_report_review_detail,
        name="report_review_detail",
    ),
    path(
        "workspaces/<int:workspace_pk>/report-review/upload/",
        report_views.fyp_report_review_upload,
        name="report_review_upload",
    ),
    path(
        "workspaces/<int:workspace_pk>/report-review/request-ai/",
        report_views.fyp_report_review_request_ai,
        name="report_review_request_ai",
    ),
    path(
        "workspaces/<int:workspace_pk>/report-review/reviewer-1/",
        report_views.fyp_report_review_reviewer_1,
        name="report_review_reviewer_1",
    ),
    path(
        "workspaces/<int:workspace_pk>/report-review/reviewer-1/submit/",
        report_views.fyp_report_review_reviewer_1_submit,
        name="report_review_reviewer_1_submit",
    ),
    path(
        "workspaces/<int:workspace_pk>/report-review/reviewer-2/",
        report_views.fyp_report_review_reviewer_2,
        name="report_review_reviewer_2",
    ),
    path(
        "workspaces/<int:workspace_pk>/report-review/finalize/",
        report_views.fyp_report_review_finalize,
        name="report_review_finalize",
    ),
    path(
        "proposals/<int:proposal_pk>/request-ai-review/",
        views.fyp_request_ai_proposal_review,
        name="request_ai_proposal_review",
    ),
    path(
        "proposals/<int:proposal_pk>/ai-review-poll/",
        views.fyp_proposal_ai_review_poll,
        name="proposal_ai_review_poll",
    ),
    path("templates/", views.fyp_list, name="list"),
    path("my-projects/", views.fyp_my_projects, name="my_projects"),
    path("proposals/", views.fyp_proposals, name="proposals"),
    path("exports/", views.fyp_exports, name="exports"),
    path("monitoring/", views.fyp_monitoring, name="monitoring"),
    path("level-proposals/", views.fyp_level_proposals, name="level_proposals"),
    path("level-workspaces/", views.fyp_level_workspaces, name="level_workspaces"),
    path("pending-tasks/", views.fyp_pending_tasks, name="pending_tasks"),
    path("new/", views.fyp_create, name="create"),
    path("<int:pk>/", views.fyp_detail, name="detail"),
    path("<int:pk>/edit/", views.fyp_edit, name="edit"),
    path("<int:pk>/supervisors/", views.fyp_supervisor_manage, name="supervisor_manage"),
    path("<int:pk>/open/", views.fyp_open, name="open"),
    path("<int:pk>/lock/", views.fyp_lock, name="lock"),
    path("<int:pk>/export/", views.fyp_export_docx, name="export_docx"),
    path("<int:pk>/assign-supervisor/", views.fyp_assign_supervisor, name="assign_supervisor"),
    path("<int:pk>/remove-supervisor/", views.fyp_remove_supervisor, name="remove_supervisor"),
    path(
        "<int:pk>/update-supervisor-proposal-count/",
        views.fyp_update_supervisor_proposal_count,
        name="update_supervisor_proposal_count",
    ),
    path("assignment/<int:assignment_id>/proposals/", views.fyp_supervisor_proposals, name="supervisor_proposals"),
    path("proposal/<int:pk>/", views.fyp_proposal_edit, name="proposal_edit"),
    path("proposal/<int:pk>/send-to-panel/", views.fyp_send_proposal_to_panel, name="send_proposal_to_panel"),
    path("proposal/<int:pk>/revise/", views.fyp_proposal_revision, name="proposal_revision"),
    path("proposal/<int:pk>/panel-review/", views.fyp_panel_review, name="panel_review"),
    path("proposal/<int:pk>/queue-hou/", views.fyp_queue_hou, name="queue_hou"),
    path("proposal/<int:pk>/hou-decision/", views.fyp_hou_decision, name="hou_decision"),
    path("proposal/<int:pk>/students/", views.fyp_student_assignments, name="student_assignments"),
    path(
        "proposal/<int:pk>/students/<int:student_pk>/remove/",
        views.fyp_student_remove,
        name="student_remove",
    ),
    path("proposal/<int:pk>/toggle-hou/", views.fyp_proposal_toggle_hou, name="proposal_toggle_hou"),
    path("<int:pk>/submit-hou-package/", views.fyp_submit_hou_package, name="submit_hou_package"),
    path("<int:pk>/hou-review/", views.fyp_hou_review, name="hou_review"),
    path("hou-queue/", views.fyp_hou_queue, name="hou_queue"),
    path("corrections/", views.fyp_correction_queue, name="correction_queue"),
    path("corrections/level/", views.fyp_correction_level_queue, name="correction_level_queue"),
    path("corrections/<int:pk>/", views.fyp_correction_detail, name="correction_detail"),
    path(
        "proposal/<int:pk>/request-student-correction/",
        views.fyp_request_student_correction,
        name="request_student_correction",
    ),
]
