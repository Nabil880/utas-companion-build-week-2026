"""Project workspace detail / control page context (C6A+ / H2A)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.urls import reverse

from . import document_exports as doc_exports
from . import final_assessment_record_services as far_services
from . import final_assessment_summary as fa_summary
from . import interim_presentation_services as ip_services
from . import final_presentation_services as fp_services
from . import logbook_assessment_services as la_services
from . import logbook_services
from . import permissions as perm
from . import report_review_services as rr_services
from . import student_workspace_display as student_ws_display
from . import supervisor_assessment_services as sa_services
from .assessment_plan_services import assessment_plan_status_label, get_assessment_plan_for_template
from .correction_services import PENDING_DECISION_STATUSES
from .models import (
    FYPAssessmentTaskPlanStatus,
    FYPCorrectionRequest,
    FYPProjectLogbookEntryStatus,
    FYPProjectReportReviewStatus,
    FYPProjectSupervisorAssessmentStatus,
    FYPProjectWorkspace,
)
from .proposals_display import _coordinator_display_name

FUTURE_WORKSPACE_SECTIONS: tuple[tuple[str, str], ...] = ()

COMPONENT_WEIGHTS: tuple[tuple[str, str, int], ...] = (
    ("logbook_score", "Project Logbook score", 5),
    ("supervisor", "Supervisor Assessment", 40),
    ("interim", "Interim Presentation", 10),
    ("final_presentation", "Final Presentation / Poster", 30),
    ("report_review", "Report Review", 15),
)

HUB_LONG_COPY_MARKERS: tuple[str, ...] = (
    "Official supervisor mark list structure",
    "Panel-based interim presentation",
    "Panel-based final presentation/poster",
    "will be available after supervisor assessment is finalized",
    "will be available after interim marks are finalized",
    "will be available after final presentation marks are finalized",
    "will be available after Reviewer 2 finalizes",
    "Logbook score is owned by Level Project Coordinator",
)


def _workspace_user_role(user: AbstractBaseUser, workspace: FYPProjectWorkspace) -> str:
    template = workspace.template
    if user.is_superuser:
        return "supervisor" if workspace.supervisor_id == user.id else "coordinator"
    if workspace.supervisor_id == user.id:
        return "supervisor"
    if perm.user_is_hou_for_template(user, template) or perm.user_is_hod_for_template(user, template):
        return "hou"
    if perm.user_is_upc_for_template(user, template):
        return "upc"
    if perm.user_is_program_coordinator_for_template(user, template):
        return "pc"
    if perm.user_is_assigned_project_coordinator(user, template):
        from .models import FYPTemplateProjectCoordinator

        if FYPTemplateProjectCoordinator.objects.filter(
            template=template,
            user=user,
            level=workspace.level,
        ).exists():
            return "level_pc"
    return "viewer"


def _action(label: str, url: str, *, primary: bool = False) -> dict:
    return {"label": label, "url": url, "primary": primary}


def _supervisor_score_label(sa_summary: dict) -> str:
    assessment = sa_summary.get("assessment")
    if assessment is None:
        return "—"
    mark_row = (
        assessment.student_marks.filter(total_mark__isnull=False)
        .order_by("proposal_student__student_name")
        .first()
    )
    if mark_row is not None and mark_row.total_mark is not None:
        return f"{mark_row.total_mark} / 40"
    return "—"


def _supervisor_score_display(sa_summary: dict) -> str:
    label = _supervisor_score_label(sa_summary)
    return "—/40" if label == "—" else label


def _panel_score_label(assessment, *, max_score: int) -> str:
    if assessment is None:
        return "—"
    mark_row = assessment.student_marks.filter(total_mark__isnull=False).order_by("proposal_student__student_name").first()
    if mark_row is not None and mark_row.total_mark is not None:
        return f"{mark_row.total_mark} / {max_score}"
    return "—"


def _report_review_score_label(rr_summary: dict) -> str:
    report_review = rr_summary.get("report_review")
    if report_review is None or report_review.status != FYPProjectReportReviewStatus.FINALIZED:
        return "—"
    mark_row = report_review.student_marks.filter(total_mark__isnull=False).order_by("proposal_student__student_name").first()
    if mark_row is not None and mark_row.total_mark is not None:
        return f"{mark_row.total_mark} / 15"
    return "—"


def _component_status_label(component: dict) -> str:
    return component.get("status_label") or "Not started"


def _build_component_rows(
    *,
    workspace: FYPProjectWorkspace,
    user: AbstractBaseUser,
    fa_components: list[dict],
    la_summary: dict,
    sa_summary: dict,
    ip_summary: dict,
    fp_summary: dict,
    rr_summary: dict,
    logbook_assessment_detail_url: str,
    logbook_assessment_edit_url: str,
    sa_detail_url: str,
    sa_edit_url: str,
    ip_detail_url: str,
    fp_detail_url: str,
    rr_detail_url: str,
    can_edit_logbook_assessment: bool,
    can_enter_sa: bool,
    can_view_sa: bool,
    can_view_ip: bool,
    can_view_fp: bool,
    can_view_report_review: bool,
) -> list[dict]:
    component_by_key = {row["key"]: row for row in fa_components}
    logbook_component = component_by_key.get("logbook", {})
    supervisor_component = component_by_key.get("supervisor", {})
    interim_component = component_by_key.get("interim", {})
    final_component = component_by_key.get("final_presentation", {})
    report_component = component_by_key.get("report_review", {})

    logbook_action_url = logbook_assessment_edit_url if can_edit_logbook_assessment else logbook_assessment_detail_url
    sa_action_url = sa_edit_url if can_enter_sa else sa_detail_url

    rows = [
        {
            "key": "logbook_score",
            "label": "Project Logbook score",
            "weight": 5,
            "status": _component_status_label(logbook_component) if not la_summary["excluded_from_plan"] else "Excluded",
            "score": la_summary.get("score_label") or "—",
            "action_label": "Open",
            "action_url": logbook_action_url if (can_edit_logbook_assessment or perm.user_may_view_logbook_assessment(user, workspace)) else "",
        },
        {
            "key": "supervisor",
            "label": "Supervisor Assessment",
            "weight": 40,
            "status": _component_status_label(supervisor_component) if not sa_summary["excluded_from_plan"] else "Excluded",
            "score": _supervisor_score_label(sa_summary),
            "action_label": "Open",
            "action_url": sa_action_url if (can_enter_sa or can_view_sa) else "",
        },
        {
            "key": "interim",
            "label": "Interim Presentation",
            "weight": 10,
            "status": _component_status_label(interim_component) if not ip_summary["excluded_from_plan"] else "Excluded",
            "score": _panel_score_label(ip_summary.get("assessment"), max_score=10),
            "action_label": "Open",
            "action_url": ip_detail_url if can_view_ip else "",
        },
        {
            "key": "final_presentation",
            "label": "Final Presentation / Poster",
            "weight": 30,
            "status": _component_status_label(final_component) if not fp_summary["excluded_from_plan"] else "Excluded",
            "score": _panel_score_label(fp_summary.get("assessment"), max_score=30),
            "action_label": "Open",
            "action_url": fp_detail_url if can_view_fp else "",
        },
        {
            "key": "report_review",
            "label": "Report Review",
            "weight": 15,
            "status": _component_status_label(report_component) if not rr_summary["excluded_from_plan"] else "Excluded",
            "score": _report_review_score_label(rr_summary),
            "action_label": "Open",
            "action_url": rr_detail_url if can_view_report_review else "",
        },
    ]
    return rows


def _build_next_actions(
    *,
    user: AbstractBaseUser,
    workspace: FYPProjectWorkspace,
    role: str,
    student_entry: dict,
    logbook_new_url: str,
    can_create_logbook: bool,
    sa_edit_url: str,
    sa_detail_url: str,
    can_enter_sa: bool,
    can_view_sa: bool,
    logbook_assessment_detail_url: str,
    logbook_assessment_edit_url: str,
    can_edit_logbook_assessment: bool,
    can_view_logbook_assessment: bool,
    ip_detail_url: str,
    can_view_ip: bool,
    fp_detail_url: str,
    can_view_fp: bool,
    rr_detail_url: str,
    can_view_report_review: bool,
    can_upload_report: bool,
    fa_summary_url: str,
    can_view_fa_summary: bool,
    bulk_workspace_docx_export_url: str,
    can_download_bulk_workspace_docx: bool,
) -> dict:
    candidates: list[dict] = []

    if role == "supervisor":
        if can_create_logbook:
            candidates.append(_action("Add logbook entry", logbook_new_url))
        if can_enter_sa:
            candidates.append(_action("Enter supervisor assessment marks", sa_edit_url))
        elif can_view_sa:
            candidates.append(_action("View supervisor assessment", sa_detail_url))
        if student_entry.get("manage_students_url"):
            candidates.append(_action("Manage students", student_entry["manage_students_url"]))
        if can_view_fa_summary:
            candidates.append(_action("View assessment summary", fa_summary_url))
    elif role == "level_pc":
        if can_edit_logbook_assessment:
            candidates.append(_action("Enter logbook score", logbook_assessment_edit_url))
        elif can_view_logbook_assessment:
            candidates.append(_action("View logbook score", logbook_assessment_detail_url))
        if can_view_ip:
            candidates.append(_action("View interim presentation", ip_detail_url))
        if can_view_fp:
            candidates.append(_action("View final presentation / poster", fp_detail_url))
        if can_view_report_review:
            candidates.append(_action("Open report review", rr_detail_url))
    elif role in ("pc", "upc"):
        if can_view_fa_summary:
            candidates.append(_action("View assessment summary", fa_summary_url))
        if can_download_bulk_workspace_docx:
            candidates.append(_action("Download workspace DOCX bundle", bulk_workspace_docx_export_url))
        if can_upload_report or can_view_report_review:
            candidates.append(_action("Open report review", rr_detail_url))
        if can_view_logbook_assessment:
            candidates.append(_action("View logbook score", logbook_assessment_detail_url))
        if can_view_ip:
            candidates.append(_action("View interim presentation", ip_detail_url))
        if can_view_fp:
            candidates.append(_action("View final presentation / poster", fp_detail_url))
    elif role == "hou":
        if can_view_fa_summary:
            candidates.append(_action("View assessment summary", fa_summary_url))
        if can_download_bulk_workspace_docx:
            candidates.append(_action("Download workspace DOCX bundle", bulk_workspace_docx_export_url))
        if can_view_report_review:
            candidates.append(_action("Open report review", rr_detail_url))
    else:
        if can_view_fa_summary:
            candidates.append(_action("View assessment summary", fa_summary_url))

    primary = candidates[:3]
    more = candidates[3:]
    return {
        "primary_actions": [{**action, "primary": True} for action in primary],
        "more_actions": more,
    }


def _build_assessment_plan_summary(
    *,
    plan,
    plan_approved: bool,
    template,
    cycle,
) -> dict:
    plan_url = reverse(
        "final_year_projects:assessment_task_plan",
        args=[cycle.pk, template.pk],
    )
    if plan is None:
        return {
            "status_label": "Not prepared",
            "summary_line": "Assessment plan not prepared yet.",
            "weights_line": "",
            "component_count": 0,
            "total_weight": 0,
            "plan_url": plan_url,
        }
    items = list(plan.items.all()) if plan_approved else []
    total_weight = sum(item.weight for item in items) if items else 0
    if plan_approved and items:
        weights_line = " · ".join(f"{item.title} {item.weight}%" for item in items)
    elif plan_approved:
        weights_line = (
            "Project Logbook 5% · Supervisor Assessment 40% · Interim 10% · "
            "Final/Poster 30% · Report Review 15%"
        )
        total_weight = 100
    else:
        weights_line = ""
    if plan_approved:
        component_count = len(items) if items else 5
        display_weight = total_weight or 100
        total_display = (
            int(display_weight) if float(display_weight).is_integer() else display_weight
        )
        summary_line = f"{component_count} components · Total weight {total_display}%"
    else:
        component_count = 0
        summary_line = assessment_plan_status_label(plan)
    return {
        "status_label": assessment_plan_status_label(plan),
        "summary_line": summary_line,
        "weights_line": weights_line,
        "component_count": component_count if plan_approved else 0,
        "total_weight": total_weight if plan_approved else 0,
        "plan_url": plan_url,
    }


def _build_documents_summary(
    *,
    exports_enabled: bool,
    can_download_bulk_workspace_docx: bool,
    bulk_workspace_docx_export_url: str,
    export_links: list[dict],
) -> dict:
    finalized_links = [row for row in export_links if row.get("available")]
    return {
        "exports_enabled": exports_enabled,
        "bundle_available": can_download_bulk_workspace_docx,
        "bundle_url": bulk_workspace_docx_export_url if can_download_bulk_workspace_docx else "",
        "finalized_count": len(finalized_links),
        "export_links": export_links,
        "pending_note": "Available after finalization",
    }


def _build_final_summary_compact(
    *,
    fa_summary_data: dict,
    fa_record_summary: dict,
    la_summary: dict,
    sa_summary: dict,
    ip_summary: dict,
    fp_summary: dict,
    rr_summary: dict,
    fa_summary_url: str,
    can_view_fa_summary: bool,
) -> dict:
    completion = fa_summary_data["completion"]
    student_rows = fa_summary_data.get("student_rows") or []
    total_label = "— / 100"
    if student_rows:
        row = student_rows[0]
        if row.get("final_assessment_total_label"):
            total_label = row["final_assessment_total_label"]
        elif row.get("available_total") is not None and row["available_total"] > 0:
            total_label = (
                f"{fa_summary._format_mark_display(row['available_total'])} / "
                f"{fa_summary._format_mark_display(fa_summary.FULL_ASSESSMENT_MAX)}"
            )

    breakdown_parts = [
        f"Logbook {la_summary.get('score_label') or '—/5'}",
        f"Supervisor {_supervisor_score_display(sa_summary)}",
        f"Interim {_panel_score_label(ip_summary.get('assessment'), max_score=10)}",
        f"Final {_panel_score_label(fp_summary.get('assessment'), max_score=30)}",
        f"Report {_report_review_score_label(rr_summary)}",
    ]
    missing = completion.get("missing_components") or []
    return {
        "completion_label": (
            f"{completion['finalized_component_count']} / {completion['total_scorable_components']} "
            "components finalized"
        ),
        "total_label": total_label,
        "record_status_label": fa_record_summary.get("status_label") or "Not prepared",
        "breakdown_line": " · ".join(breakdown_parts),
        "missing_components": missing,
        "show_missing_details": bool(missing),
        "summary_url": fa_summary_url,
        "can_view": can_view_fa_summary,
    }


def _active_correction_indicator(proposal) -> dict:
    request_obj = (
        FYPCorrectionRequest.objects.filter(
            proposal=proposal,
            status__in=PENDING_DECISION_STATUSES,
        )
        .order_by("-created_at")
        .first()
    )
    if request_obj is None:
        return {"has_active_correction": False, "label": "", "url": ""}
    return {
        "has_active_correction": True,
        "label": "Open correction request",
        "url": reverse("final_year_projects:correction_detail", args=[request_obj.pk]),
    }


def build_workspace_control(
    *,
    user: AbstractBaseUser,
    workspace: FYPProjectWorkspace,
    proposal,
    template,
    cycle,
    students: list,
    student_summary: str,
    supervisor_name: str,
    plan,
    plan_approved: bool,
    logbook_summary: dict,
    la_summary: dict,
    sa_summary: dict,
    ip_summary: dict,
    fp_summary: dict,
    rr_summary: dict,
    fa_summary_data: dict,
    fa_record_summary: dict,
    exports_enabled: bool,
    can_create_logbook: bool,
    logbook_new_url: str,
    can_edit_logbook_assessment: bool,
    can_view_logbook_assessment: bool,
    logbook_assessment_detail_url: str,
    logbook_assessment_edit_url: str,
    can_enter_sa: bool,
    can_view_sa: bool,
    sa_detail_url: str,
    sa_edit_url: str,
    can_view_ip: bool,
    ip_detail_url: str,
    can_view_fp: bool,
    fp_detail_url: str,
    can_view_report_review: bool,
    can_upload_report: bool,
    rr_detail_url: str,
    can_view_fa_summary: bool,
    fa_summary_url: str,
    can_download_bulk_workspace_docx: bool,
    bulk_workspace_docx_export_url: str,
    export_links: list[dict],
) -> dict:
    role = _workspace_user_role(user, workspace)
    student_entry = student_ws_display.build_student_workspace_entry_context(
        user, proposal=proposal, template=template
    )
    correction = _active_correction_indicator(proposal)
    fa_components = fa_summary_data.get("components") or fa_summary.get_component_statuses(workspace)

    latest_meeting = "None"
    if logbook_summary.get("latest_entry_date"):
        latest_meeting = str(logbook_summary["latest_entry_date"])

    open_logbook_url = "#logbook-meetings"
    recent = logbook_summary.get("recent_entries") or []
    if recent:
        open_logbook_url = reverse("final_year_projects:logbook_entry_detail", args=[recent[0].pk])

    return {
        "project": {
            "title": workspace.title,
            "specialization": template.specialization,
            "level_label": workspace.get_level_display(),
            "cycle_label": cycle.display_name if cycle else "",
            "supervisor_name": supervisor_name,
            "student_summary": student_summary,
            "student_count": workspace.student_count,
            "status_label": workspace.get_status_display(),
            "reference_code": workspace.reference_code or "",
        },
        "next_actions": _build_next_actions(
            user=user,
            workspace=workspace,
            role=role,
            student_entry=student_entry,
            logbook_new_url=logbook_new_url,
            can_create_logbook=can_create_logbook,
            sa_edit_url=sa_edit_url,
            sa_detail_url=sa_detail_url,
            can_enter_sa=can_enter_sa,
            can_view_sa=can_view_sa,
            logbook_assessment_detail_url=logbook_assessment_detail_url,
            logbook_assessment_edit_url=logbook_assessment_edit_url,
            can_edit_logbook_assessment=can_edit_logbook_assessment,
            can_view_logbook_assessment=can_view_logbook_assessment,
            ip_detail_url=ip_detail_url,
            can_view_ip=can_view_ip,
            fp_detail_url=fp_detail_url,
            can_view_fp=can_view_fp,
            rr_detail_url=rr_detail_url,
            can_view_report_review=can_view_report_review,
            can_upload_report=can_upload_report,
            fa_summary_url=fa_summary_url,
            can_view_fa_summary=can_view_fa_summary,
            bulk_workspace_docx_export_url=bulk_workspace_docx_export_url,
            can_download_bulk_workspace_docx=can_download_bulk_workspace_docx,
        ),
        "student_group": {
            "count": workspace.student_count,
            "summary": student_summary,
            "names_line": student_summary,
            "manage_students_url": student_entry.get("manage_students_url") or "",
            "manage_students_label": student_entry.get("students_action_label") or "Manage students",
            "show_manage_link": bool(student_entry.get("manage_students_url")),
            "correction": correction,
        },
        "assessment_plan_summary": _build_assessment_plan_summary(
            plan=plan,
            plan_approved=plan_approved,
            template=template,
            cycle=cycle,
        ),
        "component_rows": _build_component_rows(
            workspace=workspace,
            user=user,
            fa_components=fa_components,
            la_summary=la_summary,
            sa_summary=sa_summary,
            ip_summary=ip_summary,
            fp_summary=fp_summary,
            rr_summary=rr_summary,
            logbook_assessment_detail_url=logbook_assessment_detail_url,
            logbook_assessment_edit_url=logbook_assessment_edit_url,
            sa_detail_url=sa_detail_url,
            sa_edit_url=sa_edit_url,
            ip_detail_url=ip_detail_url,
            fp_detail_url=fp_detail_url,
            rr_detail_url=rr_detail_url,
            can_edit_logbook_assessment=can_edit_logbook_assessment,
            can_enter_sa=can_enter_sa,
            can_view_sa=can_view_sa,
            can_view_ip=can_view_ip,
            can_view_fp=can_view_fp,
            can_view_report_review=can_view_report_review,
        ),
        "logbook_meetings": {
            "total_entries": logbook_summary.get("total_entries", 0),
            "latest_meeting": latest_meeting,
            "add_entry_url": logbook_new_url if can_create_logbook else "",
            "open_logbook_url": open_logbook_url,
            "can_add_entry": can_create_logbook,
        },
        "final_summary": _build_final_summary_compact(
            fa_summary_data=fa_summary_data,
            fa_record_summary=fa_record_summary,
            la_summary=la_summary,
            sa_summary=sa_summary,
            ip_summary=ip_summary,
            fp_summary=fp_summary,
            rr_summary=rr_summary,
            fa_summary_url=fa_summary_url,
            can_view_fa_summary=can_view_fa_summary,
        ),
        "documents": _build_documents_summary(
            exports_enabled=exports_enabled,
            can_download_bulk_workspace_docx=can_download_bulk_workspace_docx,
            bulk_workspace_docx_export_url=bulk_workspace_docx_export_url,
            export_links=export_links,
        ),
        "role": role,
    }


def build_project_workspace_detail_context(
    *,
    user: AbstractBaseUser,
    workspace: FYPProjectWorkspace,
) -> dict:
    proposal = workspace.proposal
    template = workspace.template
    cycle = workspace.unit_cycle
    students = list(proposal.students.order_by("student_name", "pk"))
    student_names = [s.student_name or s.student_id for s in students]
    if len(student_names) > 3:
        student_summary = f"{', '.join(student_names[:3])}, +{len(student_names) - 3} more"
    else:
        student_summary = ", ".join(student_names) if student_names else "—"

    plan = get_assessment_plan_for_template(template)
    plan_approved = plan is not None and plan.status == FYPAssessmentTaskPlanStatus.APPROVED

    supervisor_name = workspace.supervisor_name or (
        _coordinator_display_name(workspace.supervisor) if workspace.supervisor else "—"
    )

    exports_enabled = doc_exports.require_fyp_docx_exports_enabled()
    logbook_summary = logbook_services.get_workspace_logbook_summary(workspace)
    la_summary = la_services.get_workspace_logbook_assessment_summary(workspace)
    sa_summary = sa_services.get_workspace_supervisor_assessment_summary(workspace)
    ip_summary = ip_services.get_workspace_interim_presentation_summary(workspace)
    fp_summary = fp_services.get_workspace_final_presentation_summary(workspace)
    rr_summary = rr_services.get_workspace_report_review_summary(workspace)
    fa_summary_data = fa_summary.get_project_final_assessment_summary(workspace)
    fa_record_summary = far_services.get_final_assessment_record_summary(workspace, user=user)

    logbook_assessment_detail_url = reverse(
        "final_year_projects:logbook_assessment_detail",
        args=[workspace.pk],
    )
    logbook_assessment_edit_url = reverse(
        "final_year_projects:logbook_assessment_edit",
        args=[workspace.pk],
    )
    sa_detail_url = reverse("final_year_projects:supervisor_assessment_detail", args=[workspace.pk])
    sa_edit_url = reverse("final_year_projects:supervisor_assessment_edit", args=[workspace.pk])
    ip_detail_url = reverse("final_year_projects:interim_presentation_detail", args=[workspace.pk])
    fp_detail_url = reverse("final_year_projects:final_presentation_detail", args=[workspace.pk])
    rr_detail_url = reverse("final_year_projects:report_review_detail", args=[workspace.pk])
    fa_summary_url = reverse("final_year_projects:final_assessment_summary", args=[workspace.pk])
    logbook_new_url = reverse("final_year_projects:logbook_entry_create", args=[workspace.pk])
    bulk_workspace_docx_export_url = reverse(
        "final_year_projects:bulk_workspace_fyp_docx_export",
        args=[workspace.pk],
    )

    can_edit_logbook_assessment = perm.user_may_edit_logbook_assessment(user, workspace)
    can_view_logbook_assessment = perm.user_may_view_logbook_assessment(user, workspace)
    can_create_logbook = perm.user_may_create_logbook_entry(user, workspace)
    can_enter_sa = perm.user_may_enter_supervisor_assessment(user, workspace)
    can_view_sa = perm.user_may_view_supervisor_assessment(user, workspace)
    can_view_ip = perm.user_may_view_interim_presentation_assessment(user, workspace)
    can_view_fp = perm.user_may_view_final_presentation_assessment(user, workspace)
    can_view_report_review = perm.user_may_view_report_review(user, workspace)
    can_upload_report = perm.user_may_upload_report_for_review(user, workspace)
    can_view_fa_summary = perm.user_may_view_final_assessment_summary(user, workspace)
    can_download_bulk_workspace_docx = (
        exports_enabled and perm.user_may_export_bulk_workspace_fyp_docx(user, workspace)
    )

    can_export_supervisor = (
        exports_enabled
        and perm.user_may_export_supervisor_mark_list_docx(user, workspace)
        and sa_summary.get("status_code") == FYPProjectSupervisorAssessmentStatus.FINALIZED
    )
    can_export_interim = (
        exports_enabled
        and perm.user_may_export_interim_presentation_marks_docx(user, workspace)
        and ip_summary.get("status_code") == "FINALIZED"
    )
    can_export_final = (
        exports_enabled
        and perm.user_may_export_final_presentation_poster_marks_docx(user, workspace)
        and fp_summary.get("status_code") == "FINALIZED"
    )
    can_export_report = (
        exports_enabled
        and perm.user_may_export_report_review_committee_marks_docx(user, workspace)
        and rr_summary.get("status_code") == FYPProjectReportReviewStatus.FINALIZED
    )
    logbook_export_count = 0
    if exports_enabled:
        for entry in logbook_summary.get("recent_entries") or []:
            if (
                entry.status == FYPProjectLogbookEntryStatus.REVIEWED
                and perm.user_may_export_project_group_logbook_entry_docx(user, entry)
            ):
                logbook_export_count += 1

    export_links = [
        {
            "label": "Supervisor Mark List",
            "url": reverse("final_year_projects:supervisor_mark_list_docx_export", args=[workspace.pk]),
            "available": can_export_supervisor,
        },
        {
            "label": "Interim Presentation Marks",
            "url": reverse("final_year_projects:interim_presentation_marks_docx_export", args=[workspace.pk]),
            "available": can_export_interim,
        },
        {
            "label": "Final Presentation / Poster Marks",
            "url": reverse("final_year_projects:final_presentation_poster_marks_docx_export", args=[workspace.pk]),
            "available": can_export_final,
        },
        {
            "label": "Report Review Marks",
            "url": reverse("final_year_projects:report_review_committee_marks_docx_export", args=[workspace.pk]),
            "available": can_export_report,
        },
    ]
    if logbook_export_count:
        export_links.append(
            {
                "label": f"Project Group Logbook ({logbook_export_count} meeting{'s' if logbook_export_count != 1 else ''})",
                "url": "",
                "available": True,
            }
        )

    workspace_control = build_workspace_control(
        user=user,
        workspace=workspace,
        proposal=proposal,
        template=template,
        cycle=cycle,
        students=students,
        student_summary=student_summary,
        supervisor_name=supervisor_name,
        plan=plan,
        plan_approved=plan_approved,
        logbook_summary=logbook_summary,
        la_summary=la_summary,
        sa_summary=sa_summary,
        ip_summary=ip_summary,
        fp_summary=fp_summary,
        rr_summary=rr_summary,
        fa_summary_data=fa_summary_data,
        fa_record_summary=fa_record_summary,
        exports_enabled=exports_enabled,
        can_create_logbook=can_create_logbook,
        logbook_new_url=logbook_new_url,
        can_edit_logbook_assessment=can_edit_logbook_assessment,
        can_view_logbook_assessment=can_view_logbook_assessment,
        logbook_assessment_detail_url=logbook_assessment_detail_url,
        logbook_assessment_edit_url=logbook_assessment_edit_url,
        can_enter_sa=can_enter_sa,
        can_view_sa=can_view_sa,
        sa_detail_url=sa_detail_url,
        sa_edit_url=sa_edit_url,
        can_view_ip=can_view_ip,
        ip_detail_url=ip_detail_url,
        can_view_fp=can_view_fp,
        fp_detail_url=fp_detail_url,
        can_view_report_review=can_view_report_review,
        can_upload_report=can_upload_report,
        rr_detail_url=rr_detail_url,
        can_view_fa_summary=can_view_fa_summary,
        fa_summary_url=fa_summary_url,
        can_download_bulk_workspace_docx=can_download_bulk_workspace_docx,
        bulk_workspace_docx_export_url=bulk_workspace_docx_export_url,
        export_links=export_links,
    )

    return {
        "workspace": workspace,
        "template": template,
        "cycle": cycle,
        "workspace_control": workspace_control,
        "future_sections": FUTURE_WORKSPACE_SECTIONS,
    }
