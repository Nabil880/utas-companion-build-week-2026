from __future__ import annotations

import json
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST
from django.utils import timezone
from django.conf import settings
from pathlib import Path

from apps.accounts.models import StaffProfile
from apps.accounts.final_approver import (
    TARGET_FINAL_APPROVER_LABEL,
    final_approver_candidates_for_record,
    get_workflow_submitter,
    record_requires_alternate_final_approver,
    validate_final_approver_selection,
)
from apps.catalog.models import Course
from apps.cdp_builder.access import user_can_use_cdp_for_course_grade_analysis
from apps.artifacts.models import Artifact
from apps.final_results.absent_percentage_pdf import parse_class_absent_percentage_pdf
from apps.final_results.cims_verification import (
    CIMS_ARTIFACT_TYPE,
    build_cims_package_display_rows,
    cims_comparison_status_badge_variant,
    cims_package_status_badge_variant,
    legacy_cims_uploads_for_offering,
    latest_cims_verification,
    user_may_submit_cims_package_to_ac_head,
    user_may_upload_cims_pdf_to_package,
    user_may_upload_cims_verification,
    user_may_view_cims_ac_head_table,
    user_may_view_cims_package,
    user_may_view_cims_verification,
    visible_cims_packages_for_ac_head,
    build_cims_ac_head_table_rows,
    user_is_cims_ac_head_for_offering,
)
from apps.final_results.cims_packages import ensure_cims_packages_for_offering, submit_cims_package_to_ac_head, upload_cims_pdf_to_package
from apps.final_results.calculations import (
    ROUNDING_POLICY_LABEL,
    calculate_offering_results,
    get_active_theory_components,
    summarize_offering_marks_readiness,
)
from apps.final_results.exports import (
    build_merged_report_export,
    build_student_marks_list_export,
    build_theory_marks_entry_export,
)
from apps.final_results.forms import (
    CanonicalAbsentPdfUploadForm,
    CimsMarksPdfUploadForm,
    FinalResultsGradeJustificationForm,
    FinalResultsMergedReportNotesForm,
    FinalResultsReportMetadataForm,
    FinalResultsStartForm,
)
from apps.final_results.grade_justification import (
    compute_grade_justification_metrics,
    grade_justification_submission_blockers,
    offering_matches_grade_justification_summary_row,
    user_may_view_grade_justification_summary,
)
from apps.final_results.models import (
    FinalResultsCimsVerification,
    FinalResultsCimsVerificationPackage,
    FinalResultsImport,
    FinalResultsLabActivityMark,
    FinalResultsLabEntryRequest,
    FinalResultsLabMark,
    FinalResultsOffering,
    FinalResultsTheoryMark,
)
from apps.final_results.reporting import (
    build_mid_analysis_context,
    build_theory_marks_report_context,
)
from apps.final_results.reporting import build_student_marks_report_context
from apps.final_results.docx_exports import (
    render_student_marks_report_docx,
    resolve_official_smr_template_path,
)
from apps.final_results.signature_utils import attach_signature_from_request
from apps.final_results.hou_saved_signature import attach_hou_signature_for_approval
from apps.accounts.saved_signature import get_active_saved_signature
from apps.final_results.final_results_pc_approval import (
    CGA_DEPUTY_PC_HELPER,
    CGA_DEPUTY_PC_LABEL,
    CGA_NO_DEPUTY_PC_MESSAGE,
    CGA_PC_HELPER,
    CGA_PC_REVIEWER_LABEL,
    PC_EMPTY_CANDIDATES_ERROR,
    deputy_pc_candidates_for_offering,
    pc_assignee_is_deputy_for_offering,
    pc_stage_candidate_rows_for_offering,
    pc_stage_requires_deputy_assignee,
    pc_stage_submit_error,
    reassign_final_results_pc_to_deputy,
    selected_role_for_pc_stage_user,
    user_can_delegate_final_results_pc_review,
    user_may_act_as_final_results_pc_assignee,
    validate_program_coordinator_for_submit,
)
from apps.final_results.services import (
    MAX_LAB_ACTIVITY_COUNT,
    active_lab_entry_requests_for_offering,
    audit_final_results_offering,
    complete_lab_entry_request,
    confirm_section_contribution,
    create_lab_entry_request,
    ensure_assessment_scheme,
    ensure_blank_mark_records_for_offering,
    get_section_contribution,
    mark_lab_entry_request_opened,
    offering_delivery_branch,
    offering_has_entered_marks,
    offering_requires_section_contributions,
    offering_section_status_summary,
    replace_canonical_roster_from_import,
    return_section_contribution,
    set_lab_activity_count,
    signature_trail_context,
    submit_section_to_coordinator,
    sync_section_contributions,
    user_may_access_marks_entry,
    user_may_edit_lab_marks_via_task,
    user_may_edit_marks_for_roster_entry,
    user_may_edit_smr_report_notes,
    user_may_final_approve_final_results_offering,
    user_may_manage_offering,
    user_may_pc_act_on_final_results_offering,
    user_may_review_section_contribution,
    user_may_submit_offering_for_approval,
    user_may_submit_section_to_coordinator,
    user_may_view_offering,
    offering_sections_ready_for_coordinator_submit,
    get_course_coordinator_display_name,
    get_course_coordinator_for_offering,
    get_course_lecturer_names_display,
    get_user_cga_allowed_sections,
)
from apps.final_results.student_exam_status import derive_student_exam_status_totals, valid_exam_status
from apps.final_results.term_from_cdp import semester_and_year_for_cdp
from apps.workflows.models import Task, WorkflowInstance
from apps.dashboard.audit_scope import get_allowed_course_codes_for_user


def _norm_code(s: str) -> str:
    return "".join((s or "").upper().split())


def _norm_title(s: str) -> str:
    return " ".join((s or "").casefold().split())


ROSTER_COURSE_MISMATCH_MESSAGE = (
    "This uploaded student list appears to belong to a different course. "
    "Please upload the correct student list for this offering."
)
ROSTER_UPLOAD_CLOSED_MARKS_MESSAGE = "Student list upload is closed because marks have started."


def _preview_flags(offering: FinalResultsOffering, summary: dict) -> dict:
    parsed_code = _norm_code(summary.get("course_code") or "")
    offering_code = _norm_code(offering.course.code)
    conflict_course_code = bool(parsed_code and parsed_code != offering_code)

    parsed_title = _norm_title(summary.get("course_title") or "")
    offering_title = _norm_title(offering.course.title)
    conflict_course_title = bool(
        parsed_title
        and offering_title
        and parsed_title != offering_title
        and parsed_title not in offering_title
        and offering_title not in parsed_title
    )
    course_mismatch = conflict_course_code or conflict_course_title
    return {
        "conflict_course_code": conflict_course_code,
        "conflict_course_title": conflict_course_title,
        "course_mismatch": course_mismatch,
    }


def _roster_course_mismatch(offering: FinalResultsOffering, summary: dict) -> bool:
    return bool(_preview_flags(offering, summary).get("course_mismatch"))


@login_required
@require_http_methods(["GET", "HEAD"])
def final_results_list(request):
    """
    List workspaces created by the user. Additionally include offerings for courses in the
    viewer's audit scope (PC/HoU/HoD) even when another lecturer created them — except
    superusers, who otherwise receive every active course code and would see the entire
    institution list; they only see their own workspaces here.
    """
    base = FinalResultsOffering.objects.select_related("course", "created_by").order_by("-updated_at")
    own = base.filter(created_by=request.user)
    section_assigned = base.filter(section_contributions__lecturer=request.user)
    if request.user.is_superuser:
        offerings = own
    else:
        allowed_codes = get_allowed_course_codes_for_user(request.user)
        scoped = base.filter(course__code__in=allowed_codes) if allowed_codes else base.none()
        coordinated = base.filter(source_cdp__owner=request.user)
        offerings = (own | scoped | section_assigned | coordinated).distinct()
    return render(
        request,
        "final_results/list.html",
        {
            "courses_term": offerings,
            "show_grade_justification_summary": user_may_view_grade_justification_summary(request.user),
            "can_view_cims_ac_head_verified_results": user_may_view_cims_ac_head_table(request.user),
        },
    )


@login_required
@require_http_methods(["GET", "HEAD"])
def final_results_cims_ac_head_list(request):
    if not user_may_view_cims_ac_head_table(request.user):
        return HttpResponseForbidden("You cannot view CIMS verified results.")

    packages_qs = visible_cims_packages_for_ac_head(request.user)

    semester = (request.GET.get("semester") or "").strip()
    academic_year = (request.GET.get("academic_year") or "").strip()
    course_code = (request.GET.get("course_code") or "").strip()
    handler_q = (request.GET.get("handler") or "").strip()
    status = (request.GET.get("status") or FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD).strip()
    branch = (request.GET.get("branch") or "").strip()

    if status:
        packages_qs = packages_qs.filter(status=status)
    if semester:
        packages_qs = packages_qs.filter(offering__semester__iexact=semester)
    if academic_year:
        packages_qs = packages_qs.filter(offering__academic_year__iexact=academic_year)
    if course_code:
        packages_qs = packages_qs.filter(offering__course__code__icontains=course_code)
    if handler_q:
        from django.db.models import Q

        packages_qs = packages_qs.filter(
            Q(handler__username__icontains=handler_q)
            | Q(handler__first_name__icontains=handler_q)
            | Q(handler__last_name__icontains=handler_q)
        )
    if branch and request.user.is_superuser:
        packages_qs = packages_qs.filter(offering__branch__iexact=branch)

    packages = list(packages_qs)
    branch_choices: list[str] = []
    if request.user.is_superuser:
        branch_choices = sorted(
            {
                (pkg.offering.branch or "").strip()
                for pkg in FinalResultsCimsVerificationPackage.objects.filter(
                    status=FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD,
                ).select_related("offering")
                if (pkg.offering.branch or "").strip()
            }
        )

    return render(
        request,
        "final_results/cims_ac_head_list.html",
        {
            "table_rows": build_cims_ac_head_table_rows(packages),
            "filters": {
                "semester": semester,
                "academic_year": academic_year,
                "course_code": course_code,
                "handler": handler_q,
                "status": status,
                "branch": branch,
            },
            "show_branch_filter": request.user.is_superuser,
            "branch_choices": branch_choices,
            "status_choices": FinalResultsCimsVerificationPackage.STATUS_CHOICES,
        },
    )


def _offering_readiness_checks(offering: FinalResultsOffering, result_rows: list) -> list[dict]:
    scheme = ensure_assessment_scheme(offering)
    lab_enabled = bool(scheme.get("lab_enabled")) and bool(((scheme.get("components") or {}).get("lab") or {}).get("enabled"))

    marks_readiness = summarize_offering_marks_readiness(offering, result_rows)

    theory_items = ((scheme.get("components") or {}).get("theory") or {}).get("items") or {}
    mid_required = bool((theory_items.get("mid") or {}).get("enabled"))
    final_required = bool((theory_items.get("final_exam") or {}).get("enabled"))
    exam_dates_missing = (mid_required and not offering.mid_exam_date) or (final_required and not offering.final_exam_date)

    roster_count = offering.roster_entries.count()
    status_totals = derive_student_exam_status_totals(offering) if roster_count else None
    totals_ready = roster_count > 0 and (
        status_totals is not None and status_totals["registered_students"] == roster_count
    )

    return [
        {"label": "Theory marks", "ready": marks_readiness.theory_ready},
        {"label": "Lab marks", "ready": (not lab_enabled) or marks_readiness.lab_ready},
        {"label": "Examination dates", "ready": not exam_dates_missing},
        {"label": "Student Marks Report totals", "ready": totals_ready},
        {"label": "Final totals & grades", "ready": marks_readiness.all_ready},
    ]


@login_required
@require_http_methods(["GET", "POST"])
def final_results_offering_new(request):
    if request.method == "POST":
        form = FinalResultsStartForm(request.POST, user=request.user)
        if form.is_valid():
            course = None
            semester = ""
            academic_year = ""
            branch = ""
            source_cdp = None
            if request.user.is_superuser:
                course = form.cleaned_data["course"]
                semester = form.cleaned_data["semester"].strip()
                academic_year = form.cleaned_data["academic_year"].strip()
                branch = (form.cleaned_data.get("branch") or "").strip()
            else:
                cdp = form.cleaned_data["source_approved_cdp"]
                if not user_can_use_cdp_for_course_grade_analysis(request.user, cdp):
                    form.add_error(
                        None,
                        "You may only use an approved CDP you are authorized to use for Course Grade Analysis.",
                    )
                else:
                    branch = (cdp.branch or "").strip()
                    if not branch:
                        form.add_error(
                            None,
                            "This approved CDP does not have a delivery branch set. "
                            "Ask the Program Coordinator to update the CDP before starting Course Grade Analysis.",
                        )
                    else:
                        source_cdp = cdp
                        code = (cdp.course_code or "").strip()
                        course = Course.objects.filter(code__iexact=code).first()
                        if not course:
                            form.add_error(
                                None,
                                f"No catalog course matches «{code}». If your CDP code is correct, ask an administrator to add the course to the catalog.",
                            )
                        else:
                            semester, academic_year = semester_and_year_for_cdp(
                                semester_raw=cdp.semester or "",
                                academic_year_raw=cdp.academic_year or "",
                            )

            if course is not None and not form.errors:
                existing = FinalResultsOffering.objects.filter(
                    course=course,
                    semester=semester,
                    academic_year=academic_year,
                    branch=branch,
                ).first()
                if existing:
                    form.add_error(
                        None,
                        "Course Grade Analysis for this course, term, and branch already exists. Open it from the list.",
                    )
                else:
                    wf = WorkflowInstance.objects.create(
                        workflow_type="FINAL_RESULTS",
                        status="IN_PROGRESS",
                        context={
                            "course_code": course.code,
                            "semester": semester,
                            "academic_year": academic_year,
                            "branch": branch,
                        },
                        created_by=request.user,
                    )
                    offering = FinalResultsOffering.objects.create(
                        course=course,
                        semester=semester,
                        academic_year=academic_year,
                        branch=branch,
                        source_cdp=source_cdp,
                        workflow=wf,
                        created_by=request.user,
                    )
                    audit_final_results_offering(
                        request.user,
                        "FINAL_RESULTS_OFFERING_CREATED",
                        offering,
                        after={
                            "course_code": offering.course.code,
                            "semester": offering.semester,
                            "academic_year": offering.academic_year,
                            "branch": offering.branch,
                            "source_cdp_id": offering.source_cdp_id,
                        },
                    )
                    messages.success(request, "Course Grade Analysis workspace saved. You can upload the roster PDF next.")
                    return redirect("final_results_offering_detail", pk=offering.pk)
    else:
        form = FinalResultsStartForm(user=request.user)
    return render(request, "final_results/offering_new.html", {"form": form})


@login_required
@require_http_methods(["GET", "HEAD"])
def final_results_offering_detail(request, pk: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related(
            "course", "workflow", "created_by", "grade_justification_updated_by", "pc_assigned_to"
        ),
        pk=pk,
    )
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot view this Course Grade Analysis workspace.")
    report_metadata_form = FinalResultsReportMetadataForm(instance=offering, offering=offering)
    latest_import = offering.imports.order_by("-created_at").first()
    roster_count = offering.roster_entries.count()
    student_status_totals = derive_student_exam_status_totals(offering) if roster_count else None
    can_manage = user_may_manage_offering(request.user, offering)
    can_edit_smr_report_notes = user_may_edit_smr_report_notes(request.user, offering)
    merged_report_notes_form = (
        FinalResultsMergedReportNotesForm(instance=offering)
        if can_edit_smr_report_notes
        else None
    )
    marks_entered = offering_has_entered_marks(offering)
    roster_upload_open = can_manage and not marks_entered
    can_enter_marks = user_may_access_marks_entry(request.user, offering)
    section_workflow = offering_requires_section_contributions(offering)
    section_status_summary = None
    if section_workflow:
        sync_section_contributions(offering)
        section_status_summary = offering_section_status_summary(offering)
    scheme = ensure_assessment_scheme(offering)
    theory_created = lab_created = 0
    if roster_count and can_manage:
        theory_created, lab_created = ensure_blank_mark_records_for_offering(offering)
    result_rows = calculate_offering_results(offering) if roster_count else []
    report_context = build_theory_marks_report_context(offering) if roster_count else None
    student_marks_report = build_student_marks_report_context(offering) if roster_count else None
    mid_analysis = build_mid_analysis_context(offering) if roster_count else None
    readiness_checks = _offering_readiness_checks(offering, result_rows) if roster_count else []
    readiness_blockers = [c["label"] for c in readiness_checks if not c["ready"]]

    grade_justification_metrics = compute_grade_justification_metrics(offering) if roster_count else {}
    grade_justification_submit_blockers = (
        grade_justification_submission_blockers(offering) if roster_count else []
    )
    grade_justification_form = (
        FinalResultsGradeJustificationForm(instance=offering)
        if roster_count and can_manage
        else None
    )
    section_submit_readiness = (
        offering_sections_ready_for_coordinator_submit(offering) if section_workflow else None
    )
    section_submit_blockers = section_submit_readiness.blockers if section_submit_readiness else []
    can_submit_for_approval = user_may_submit_offering_for_approval(request.user, offering)
    may_submit = (
        can_submit_for_approval
        and offering.approval_status in {
            FinalResultsOffering.APPROVAL_DRAFT,
            FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION,
        }
        and not readiness_blockers
        and not grade_justification_submit_blockers
        and (not section_workflow or (section_submit_readiness and section_submit_readiness.ready))
    )
    pc_stage_requires_deputy = pc_stage_requires_deputy_assignee(offering, request.user)
    pc_candidates = pc_stage_candidate_rows_for_offering(offering, request.user)
    pc_stage_no_candidates = False
    if pc_stage_requires_deputy:
        if not pc_candidates:
            pc_stage_no_candidates = True
            may_submit = False
    elif may_submit and not pc_candidates:
        may_submit = False

    is_selected_ac_verifier = bool(
        offering.ac_verifier_id
        and getattr(request.user, "staff_profile", None)
        and offering.ac_verifier_id == request.user.staff_profile.id
    )
    can_act_as_pc_reviewer = user_may_act_as_final_results_pc_assignee(request.user, offering)
    can_delegate_pc = user_can_delegate_final_results_pc_review(request.user, offering)
    deputy_pc_users = (
        list(deputy_pc_candidates_for_offering(request.user, offering))
        if can_delegate_pc
        else []
    )
    pc_assignee_is_deputy = pc_assignee_is_deputy_for_offering(offering)
    workflow_submitter = get_workflow_submitter(offering)
    requires_final_approver_at_submit = (
        can_submit_for_approval
        and offering.approval_status
        in {
            FinalResultsOffering.APPROVAL_DRAFT,
            FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION,
        }
        and record_requires_alternate_final_approver(offering, workflow_submitter)
    )
    final_approver_candidates = []
    if requires_final_approver_at_submit and workflow_submitter:
        for user in final_approver_candidates_for_record(offering, workflow_submitter):
            profile = user.staff_profile
            final_approver_candidates.append(
                {
                    "user_id": user.pk,
                    "name": (profile.name or user.get_full_name() or user.username),
                }
            )
        if not final_approver_candidates:
            may_submit = False
    can_final_approve = user_may_final_approve_final_results_offering(request.user, offering)
    hou_active_saved_signature = (
        get_active_saved_signature(request.user) if can_final_approve else None
    )
    sig_trail = signature_trail_context(offering)
    course_coordinator = get_course_coordinator_for_offering(offering)
    cims_verification = (
        latest_cims_verification(offering)
        if offering.approval_status == FinalResultsOffering.APPROVAL_APPROVED
        else None
    )
    can_view_cims_verification = (
        offering.approval_status == FinalResultsOffering.APPROVAL_APPROVED
        and user_may_view_cims_verification(request.user, offering)
    )
    cims_package_rows = (
        build_cims_package_display_rows(request.user, offering)
        if can_view_cims_verification
        else []
    )
    legacy_cims_uploads = (
        list(legacy_cims_uploads_for_offering(offering))
        if can_view_cims_verification
        else []
    )
    return render(
        request,
        "final_results/offering_detail.html",
        {
            "offering": offering,
            "course_coordinator": course_coordinator,
            "course_coordinator_display": get_course_coordinator_display_name(offering),
            "course_lecturer_names_display": get_course_lecturer_names_display(offering),
            "report_metadata_form": report_metadata_form,
            "merged_report_notes_form": merged_report_notes_form,
            "can_edit_smr_report_notes": can_edit_smr_report_notes,
            "student_status_totals": student_status_totals,
            "latest_import": latest_import,
            "roster_count": roster_count,
            "can_manage": can_manage,
            "roster_upload_open": roster_upload_open,
            "marks_entered": marks_entered,
            "can_enter_marks": can_enter_marks,
            "can_submit_for_approval": can_submit_for_approval,
            "section_workflow": section_workflow,
            "section_status_summary": section_status_summary,
            "section_submit_readiness": section_submit_readiness,
            "section_submit_blockers": section_submit_blockers,
            "scheme": scheme,
            "theory_created": theory_created,
            "lab_created": lab_created,
            "result_rows": result_rows,
            "report_context": report_context,
            "student_marks_report": student_marks_report["preview"] if student_marks_report else None,
            "mid_analysis": mid_analysis,
            "readiness_checks": readiness_checks,
            "readiness_blockers": readiness_blockers,
            "may_submit_for_approval": may_submit,
            "is_selected_ac_verifier": is_selected_ac_verifier,
            "can_act_as_pc_reviewer": can_act_as_pc_reviewer,
            "can_delegate_pc": can_delegate_pc,
            "deputy_pc_users": deputy_pc_users,
            "pc_assignee_is_deputy": pc_assignee_is_deputy,
            "pc_candidates": pc_candidates,
            "pc_empty_candidates_error": PC_EMPTY_CANDIDATES_ERROR,
            "pc_stage_requires_deputy_assignee": pc_stage_requires_deputy,
            "pc_stage_label": CGA_DEPUTY_PC_LABEL if pc_stage_requires_deputy else CGA_PC_REVIEWER_LABEL,
            "pc_stage_helper": CGA_DEPUTY_PC_HELPER if pc_stage_requires_deputy else CGA_PC_HELPER,
            "pc_stage_no_candidates": pc_stage_no_candidates,
            "pc_stage_no_candidates_message": CGA_NO_DEPUTY_PC_MESSAGE,
            "requires_final_approver_at_submit": requires_final_approver_at_submit,
            "final_approver_candidates": final_approver_candidates,
            "final_approver_label": TARGET_FINAL_APPROVER_LABEL,
            "can_final_approve": can_final_approve,
            "hou_active_saved_signature": hou_active_saved_signature,
            "hou_has_active_saved_signature": hou_active_saved_signature is not None,
            "signature_trail_stages": sig_trail,
            "grade_justification_metrics": grade_justification_metrics,
            "grade_justification_submit_blockers": grade_justification_submit_blockers,
            "grade_justification_form": grade_justification_form,
            "rounding_policy_label": ROUNDING_POLICY_LABEL,
            "cims_verification": cims_verification,
            "can_view_cims_verification": can_view_cims_verification,
            "cims_package_rows": cims_package_rows,
            "legacy_cims_uploads": legacy_cims_uploads,
        },
    )


def _clear_downstream_signatures(offering: FinalResultsOffering):
    for fname in ("ac_verifier_signature_image", "pc_signature_image", "hou_signature_image"):
        fobj = getattr(offering, fname)
        if fobj:
            fobj.delete(save=False)
            setattr(offering, fname, None)
    offering.ac_verified_by = None
    offering.ac_verified_at = None
    offering.pc_signed_by = None
    offering.pc_signed_at = None
    offering.hou_approved_by = None
    offering.hou_approved_at = None
    offering.approved_at = None
    offering.submitted_to_pc_at = None
    offering.submitted_to_hou_at = None
    offering.pc_assigned_to = None


@login_required
@require_POST
def final_results_assign_deputy_pc(request, pk: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related("course", "pc_assigned_to"),
        pk=pk,
    )
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot view this Course Grade Analysis workspace.")
    if not user_can_delegate_final_results_pc_review(request.user, offering):
        return HttpResponseForbidden(
            "Only the assigned Program Coordinator may delegate this review."
        )
    uid = (request.POST.get("deputy_pc_user") or "").strip()
    if not uid:
        messages.error(request, "Select a Deputy Program Coordinator.")
        return redirect("final_results_offering_detail", pk=offering.pk)
    if not deputy_pc_candidates_for_offering(request.user, offering).filter(pk=int(uid)).exists():
        messages.error(
            request,
            "Select a Deputy Program Coordinator from the scoped list for this branch.",
        )
        return redirect("final_results_offering_detail", pk=offering.pk)
    try:
        reassign_final_results_pc_to_deputy(offering, request.user, int(uid))
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Deputy Program Coordinator assigned.")
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_POST
def final_results_approval_submit_to_ac_verifier(request, pk: int):
    """Coordinator signs and submits directly to Program Coordinator (legacy URL name retained)."""
    offering = get_object_or_404(FinalResultsOffering.objects.select_related("course", "created_by"), pk=pk)
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot view this Course Grade Analysis workspace.")
    if not user_may_submit_offering_for_approval(request.user, offering):
        return HttpResponseForbidden("Only the course coordinator can submit Course Grade Analysis for approval.")
    if offering.approval_status not in {
        FinalResultsOffering.APPROVAL_DRAFT,
        FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION,
    }:
        return HttpResponseForbidden("This offering is not in a submittable state.")

    section_readiness = offering_sections_ready_for_coordinator_submit(offering)
    if not section_readiness.ready:
        messages.error(request, "Section confirmation required before submission.")
        for msg in section_readiness.blockers:
            messages.error(request, msg)
        return redirect("final_results_offering_detail", pk=offering.pk)

    roster_count = offering.roster_entries.count()
    result_rows = calculate_offering_results(offering) if roster_count else []
    readiness_checks = _offering_readiness_checks(offering, result_rows) if roster_count else []
    blockers = [c["label"] for c in readiness_checks if not c["ready"]]
    if blockers:
        messages.error(request, "Cannot submit: missing readiness items: " + ", ".join(blockers))
        return redirect("final_results_offering_detail", pk=offering.pk)

    gj_blockers = grade_justification_submission_blockers(offering)
    if gj_blockers:
        for msg in gj_blockers:
            messages.error(request, msg)
        return redirect("final_results_offering_detail", pk=offering.pk)

    sig_err = attach_signature_from_request(request, offering, "lecturer_signature_image")
    if sig_err:
        messages.error(request, sig_err)
        return redirect("final_results_offering_detail", pk=offering.pk)

    pc_reviewer_raw = (request.POST.get("pc_reviewer_user_id") or "").strip()
    pc_submit_err = pc_stage_submit_error(offering, request.user, pc_reviewer_raw)
    if pc_submit_err:
        messages.error(request, pc_submit_err)
        return redirect("final_results_offering_detail", pk=offering.pk)

    pc_user = validate_program_coordinator_for_submit(
        offering, pc_reviewer_raw, submitter=request.user
    )
    if not pc_user:
        messages.error(request, PC_EMPTY_CANDIDATES_ERROR)
        return redirect("final_results_offering_detail", pk=offering.pk)

    submitter = get_workflow_submitter(offering)
    requires_final_approver = record_requires_alternate_final_approver(offering, submitter)
    final_approver_user = None
    if requires_final_approver:
        fa_raw = (request.POST.get("final_approver_user_id") or "").strip()
        if not fa_raw:
            messages.error(
                request,
                f"Select a {TARGET_FINAL_APPROVER_LABEL} before submitting.",
            )
            return redirect("final_results_offering_detail", pk=offering.pk)
        try:
            fa_id = int(fa_raw)
        except (TypeError, ValueError):
            messages.error(request, f"Select a valid {TARGET_FINAL_APPROVER_LABEL}.")
            return redirect("final_results_offering_detail", pk=offering.pk)
        try:
            final_approver_user = validate_final_approver_selection(
                offering,
                submitter,
                fa_id,
                pc_user_id=pc_user.pk,
            )
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
            return redirect("final_results_offering_detail", pk=offering.pk)

    prev_approval_status = offering.approval_status
    now = timezone.now()
    offering.ac_verifier = None
    offering.lecturer_signed_by = request.user
    offering.lecturer_signed_at = now
    offering.submitted_to_ac_at = None
    offering.return_remarks = ""
    offering.returned_by = None
    offering.returned_at = None
    _clear_downstream_signatures(offering)
    offering.pc_assigned_to = pc_user
    offering.final_approver_assigned_to = final_approver_user
    offering.submitted_to_pc_at = now
    offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC
    offering.save(
        update_fields=[
            "ac_verifier",
            "lecturer_signed_by",
            "lecturer_signed_at",
            "lecturer_signature_image",
            "submitted_to_ac_at",
            "return_remarks",
            "returned_by",
            "returned_at",
            "ac_verified_by",
            "ac_verified_at",
            "pc_signed_by",
            "pc_signed_at",
            "hou_approved_by",
            "hou_approved_at",
            "approved_at",
            "submitted_to_pc_at",
            "submitted_to_hou_at",
            "pc_assigned_to",
            "final_approver_assigned_to",
            "approval_status",
            "ac_verifier_signature_image",
            "pc_signature_image",
            "hou_signature_image",
            "updated_at",
        ]
    )
    audit_final_results_offering(
        request.user,
        "FINAL_RESULTS_APPROVAL_SUBMITTED_TO_PC",
        offering,
        before={"approval_status": prev_approval_status},
        after={
            "approval_status": offering.approval_status,
            "selected_user_id": pc_user.id,
            "selected_role": selected_role_for_pc_stage_user(pc_user),
            "pc_assigned_to_id": pc_user.pk,
            "branch": offering_delivery_branch(offering),
        },
    )
    if final_approver_user:
        audit_final_results_offering(
            request.user,
            "FINAL_RESULTS_FINAL_APPROVER_ASSIGNED",
            offering,
            after={
                "offering_id": offering.pk,
                "submitter_id": submitter.pk if submitter else None,
                "pc_assigned_to_id": pc_user.pk,
                "final_approver_assigned_to_id": final_approver_user.pk,
                "branch": offering_delivery_branch(offering),
                "unit": (offering.course.unit or "").strip(),
                "course_code": offering.course.code,
                "actor_id": request.user.pk,
            },
        )
    messages.success(request, "Submitted to Program Coordinator.")
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_POST
def final_results_approval_ac_return(request, pk: int):
    offering = get_object_or_404(FinalResultsOffering.objects.select_related("ac_verifier"), pk=pk)
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot view this Course Grade Analysis workspace.")
    if offering.approval_status != FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER:
        return HttpResponseForbidden("This offering is not awaiting AC verification.")
    if not (getattr(request.user, "staff_profile", None) and offering.ac_verifier_id == request.user.staff_profile.id):
        return HttpResponseForbidden("Only the selected AC verifier may return this offering.")
    remarks = (request.POST.get("return_remarks") or "").strip()
    if not remarks:
        messages.error(request, "Return remarks are required.")
        return redirect("final_results_offering_detail", pk=offering.pk)
    prev_approval_status = offering.approval_status
    now = timezone.now()
    offering.returned_by = request.user
    offering.returned_at = now
    offering.return_remarks = remarks
    offering.approval_status = FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION
    offering.save(update_fields=["returned_by", "returned_at", "return_remarks", "approval_status", "updated_at"])
    audit_final_results_offering(
        request.user,
        "FINAL_RESULTS_APPROVAL_AC_RETURNED",
        offering,
        before={"approval_status": prev_approval_status},
        after={"approval_status": offering.approval_status},
    )
    messages.success(request, "Returned to lecturer for correction.")
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_POST
def final_results_approval_ac_sign_and_send_to_pc(request, pk: int):
    offering = get_object_or_404(FinalResultsOffering.objects.select_related("ac_verifier"), pk=pk)
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot view this Course Grade Analysis workspace.")
    if offering.approval_status != FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER:
        return HttpResponseForbidden("This offering is not awaiting AC verification.")
    if not (getattr(request.user, "staff_profile", None) and offering.ac_verifier_id == request.user.staff_profile.id):
        return HttpResponseForbidden("Only the selected AC verifier may sign this offering.")
    sig_err = attach_signature_from_request(request, offering, "ac_verifier_signature_image")
    if sig_err:
        messages.error(request, sig_err)
        return redirect("final_results_offering_detail", pk=offering.pk)
    prev_approval_status = offering.approval_status
    now = timezone.now()
    offering.ac_verified_by = request.user
    offering.ac_verified_at = now
    offering.submitted_to_pc_at = now
    offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC
    offering.save(
        update_fields=[
            "ac_verifier_signature_image",
            "ac_verified_by",
            "ac_verified_at",
            "submitted_to_pc_at",
            "approval_status",
            "updated_at",
        ]
    )
    audit_final_results_offering(
        request.user,
        "FINAL_RESULTS_APPROVAL_AC_VERIFIED_SENT_PC",
        offering,
        before={"approval_status": prev_approval_status},
        after={"approval_status": offering.approval_status},
    )
    messages.success(request, "Signed by AC verifier and submitted to Program Coordinator.")
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_POST
def final_results_approval_pc_return(request, pk: int):
    offering = get_object_or_404(FinalResultsOffering, pk=pk)
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot view this Course Grade Analysis workspace.")
    if offering.approval_status != FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC:
        return HttpResponseForbidden("This offering is not awaiting Program Coordinator review.")
    if not user_may_pc_act_on_final_results_offering(request.user, offering):
        return HttpResponseForbidden("Only a scoped Program Coordinator may return this offering.")
    remarks = (request.POST.get("return_remarks") or "").strip()
    if not remarks:
        messages.error(request, "Return remarks are required.")
        return redirect("final_results_offering_detail", pk=offering.pk)
    prev_approval_status = offering.approval_status
    now = timezone.now()
    offering.returned_by = request.user
    offering.returned_at = now
    offering.return_remarks = remarks
    offering.approval_status = FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION
    offering.save(update_fields=["returned_by", "returned_at", "return_remarks", "approval_status", "updated_at"])
    audit_final_results_offering(
        request.user,
        "FINAL_RESULTS_APPROVAL_PC_RETURNED",
        offering,
        before={"approval_status": prev_approval_status},
        after={"approval_status": offering.approval_status},
    )
    messages.success(request, "Returned to lecturer for correction.")
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_POST
def final_results_approval_pc_sign_and_send_to_hou(request, pk: int):
    offering = get_object_or_404(FinalResultsOffering, pk=pk)
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot view this Course Grade Analysis workspace.")
    if offering.approval_status != FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC:
        return HttpResponseForbidden("This offering is not awaiting Program Coordinator review.")
    if not user_may_pc_act_on_final_results_offering(request.user, offering):
        return HttpResponseForbidden("Only a scoped Program Coordinator may sign this offering.")
    sig_err = attach_signature_from_request(request, offering, "pc_signature_image")
    if sig_err:
        messages.error(request, sig_err)
        return redirect("final_results_offering_detail", pk=offering.pk)
    prev_approval_status = offering.approval_status
    now = timezone.now()
    offering.pc_signed_by = request.user
    offering.pc_signed_at = now
    offering.submitted_to_hou_at = now
    offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU
    offering.save(
        update_fields=[
            "pc_signature_image",
            "pc_signed_by",
            "pc_signed_at",
            "submitted_to_hou_at",
            "approval_status",
            "updated_at",
        ]
    )
    audit_final_results_offering(
        request.user,
        "FINAL_RESULTS_APPROVAL_PC_VERIFIED_SENT_HOU",
        offering,
        before={"approval_status": prev_approval_status},
        after={"approval_status": offering.approval_status},
    )
    messages.success(request, "Signed by Program Coordinator and submitted to Head of Unit.")
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_POST
def final_results_approval_hou_return(request, pk: int):
    offering = get_object_or_404(FinalResultsOffering, pk=pk)
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot view this Course Grade Analysis workspace.")
    if offering.approval_status != FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU:
        return HttpResponseForbidden("This offering is not awaiting final approval.")
    if not user_may_final_approve_final_results_offering(request.user, offering):
        if offering.final_approver_assigned_to_id:
            return HttpResponseForbidden("Only the assigned Final Approver may return this offering.")
        return HttpResponseForbidden("Only a scoped Head of Unit may return this offering.")
    remarks = (request.POST.get("return_remarks") or "").strip()
    if not remarks:
        messages.error(request, "Return remarks are required.")
        return redirect("final_results_offering_detail", pk=offering.pk)
    prev_approval_status = offering.approval_status
    now = timezone.now()
    offering.returned_by = request.user
    offering.returned_at = now
    offering.return_remarks = remarks
    offering.approval_status = FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION
    offering.save(update_fields=["returned_by", "returned_at", "return_remarks", "approval_status", "updated_at"])
    audit_final_results_offering(
        request.user,
        "FINAL_RESULTS_APPROVAL_HOU_RETURNED",
        offering,
        before={"approval_status": prev_approval_status},
        after={"approval_status": offering.approval_status},
    )
    messages.success(request, "Returned to lecturer for correction.")
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_POST
def final_results_approval_hou_approve(request, pk: int):
    offering = get_object_or_404(FinalResultsOffering, pk=pk)
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot view this Course Grade Analysis workspace.")
    if offering.approval_status != FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU:
        return HttpResponseForbidden("This offering is not awaiting final approval.")
    if not user_may_final_approve_final_results_offering(request.user, offering):
        if offering.final_approver_assigned_to_id:
            return HttpResponseForbidden("Only the assigned Final Approver may approve this offering.")
        return HttpResponseForbidden("Only a scoped Head of Unit may approve this offering.")
    sig_err, bootstrapped = attach_hou_signature_for_approval(request, offering)
    if sig_err:
        messages.error(request, sig_err)
        return redirect("final_results_offering_detail", pk=offering.pk)
    prev_approval_status = offering.approval_status
    now = timezone.now()
    offering.hou_approved_by = request.user
    offering.hou_approved_at = now
    offering.approved_at = now
    offering.approval_status = FinalResultsOffering.APPROVAL_APPROVED
    offering.save(
        update_fields=[
            "hou_signature_image",
            "hou_approved_by",
            "hou_approved_at",
            "approved_at",
            "approval_status",
            "updated_at",
        ]
    )
    audit_final_results_offering(
        request.user,
        "FINAL_RESULTS_APPROVAL_HOU_APPROVED",
        offering,
        before={"approval_status": prev_approval_status},
        after={
            "approval_status": offering.approval_status,
            "final_approver_assigned_to_id": offering.final_approver_assigned_to_id,
            "approved_by_id": request.user.pk,
        },
    )
    messages.success(
        request,
        "Course Grade Analysis approved."
        + (
            " Your signature has been saved for future HoU approvals."
            if bootstrapped
            else ""
        ),
    )
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_POST
def final_results_report_metadata_update(request, pk: int):
    offering = get_object_or_404(FinalResultsOffering, pk=pk)
    if not user_may_manage_offering(request.user, offering):
        return HttpResponseForbidden("You cannot update report metadata for this offering.")

    form = FinalResultsReportMetadataForm(request.POST, instance=offering, offering=offering)
    if form.is_valid():
        form.save()
        messages.success(request, "Report metadata saved.")
    else:
        messages.error(request, "Please correct the report metadata fields and save again.")
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_POST
def final_results_merged_report_metadata_update(request, pk: int):
    offering = get_object_or_404(FinalResultsOffering, pk=pk)
    form_kind = (request.POST.get("form_kind") or "").strip()
    if form_kind == "notes":
        if not user_may_edit_smr_report_notes(request.user, offering):
            return HttpResponseForbidden(
                "You cannot update Student Marks Report observations for this offering."
            )
    elif not user_may_manage_offering(request.user, offering):
        return HttpResponseForbidden("You cannot update Student Marks Report fields for this offering.")

    if form_kind == "notes":
        form = FinalResultsMergedReportNotesForm(request.POST, instance=offering)
        success_message = "Student Marks Report notes saved."
    elif form_kind == "totals":
        messages.info(
            request,
            "Student Marks Report totals are calculated from status values entered on the theory marks page.",
        )
        return redirect("final_results_offering_detail", pk=offering.pk)
    else:
        form = FinalResultsMergedReportNotesForm(request.POST, instance=offering)
        success_message = "Student Marks Report notes saved."

    if form.is_valid():
        form.save()
        messages.success(request, success_message)
    else:
        messages.error(request, "Please correct the Student Marks Report fields and save again.")
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_POST
def final_results_roster_upload(request, pk: int):
    offering = get_object_or_404(FinalResultsOffering, pk=pk)
    if not user_may_manage_offering(request.user, offering):
        return HttpResponseForbidden("You cannot upload roster files for this offering.")
    if offering_has_entered_marks(offering):
        messages.error(request, ROSTER_UPLOAD_CLOSED_MARKS_MESSAGE)
        return redirect("final_results_offering_detail", pk=pk)

    form = CanonicalAbsentPdfUploadForm(request.POST, request.FILES)
    if not form.is_valid():
        for err in form.errors.get("pdf_file", ["Invalid file."]):
            messages.error(request, err)
        return redirect("final_results_offering_detail", pk=pk)

    pdf = form.cleaned_data["pdf_file"]
    pdf_bytes = pdf.read()
    if hasattr(pdf, "seek"):
        pdf.seek(0)

    artifact = Artifact.objects.create(
        artifact_type="FINAL_RESULTS_CANONICAL_ABSENT_PDF",
        workflow=offering.workflow,
        uploaded_by=request.user,
        file=pdf,
        original_name=getattr(pdf, "name", "") or "absent_percentage.pdf",
        metadata={
            "final_results_offering_id": offering.pk,
        },
    )

    try:
        parsed = parse_class_absent_percentage_pdf(pdf_bytes)
        summary = dict(parsed["summary"])
        rows = list(parsed["rows"])
        summary["parse_error"] = None
        imp = FinalResultsImport.objects.create(
            offering=offering,
            artifact=artifact,
            import_type=FinalResultsImport.IMPORT_TYPE_CANONICAL_ABSENT_PDF,
            status=FinalResultsImport.STATUS_PARSED,
            parsed_summary_json=summary,
            parsed_rows_json=rows,
            created_by=request.user,
        )
        artifact.metadata = {
            **(artifact.metadata or {}),
            "final_results_import_id": imp.pk,
        }
        artifact.save(update_fields=["metadata"])
        messages.success(request, "Student list uploaded — review the list, then confirm.")
        return redirect("final_results_import_preview", import_pk=imp.pk)
    except ValueError as e:
        FinalResultsImport.objects.create(
            offering=offering,
            artifact=artifact,
            import_type=FinalResultsImport.IMPORT_TYPE_CANONICAL_ABSENT_PDF,
            status=FinalResultsImport.STATUS_FAILED,
            parsed_summary_json={"parse_error": str(e), "warnings": []},
            parsed_rows_json=[],
            created_by=request.user,
        )
        messages.error(request, f"Could not read this PDF as a student list: {e}")
        return redirect("final_results_offering_detail", pk=pk)


@login_required
@require_http_methods(["GET", "HEAD"])
def final_results_import_preview(request, import_pk: int):
    imp = get_object_or_404(
        FinalResultsImport.objects.select_related("offering", "offering__course"),
        pk=import_pk,
    )
    if imp.status != FinalResultsImport.STATUS_PARSED:
        messages.warning(request, "This uploaded student list is not awaiting review.")
        return redirect("final_results_offering_detail", pk=imp.offering_id)

    if not user_may_manage_offering(request.user, imp.offering):
        return HttpResponseForbidden("You cannot confirm student lists for this offering.")

    summary = imp.parsed_summary_json or {}
    flags = _preview_flags(imp.offering, summary)
    rows = imp.parsed_rows_json or []
    return render(
        request,
        "final_results/import_preview.html",
        {
            "import_obj": imp,
            "offering": imp.offering,
            "summary": summary,
            "rows": rows,
            "course_mismatch_message": ROSTER_COURSE_MISMATCH_MESSAGE,
            **flags,
        },
    )


@login_required
@require_POST
def final_results_import_confirm(request, import_pk: int):
    imp = get_object_or_404(FinalResultsImport, pk=import_pk)
    if not user_may_manage_offering(request.user, imp.offering):
        return HttpResponseForbidden("You cannot confirm student lists for this offering.")

    if imp.status != FinalResultsImport.STATUS_PARSED:
        messages.error(request, "Only uploaded lists awaiting review can be confirmed.")
        return redirect("final_results_offering_detail", pk=imp.offering_id)

    if not (imp.parsed_rows_json or []):
        messages.error(request, "This student list has no students to confirm.")
        return redirect("final_results_import_preview", import_pk=imp.pk)

    if offering_has_entered_marks(imp.offering):
        messages.error(request, ROSTER_UPLOAD_CLOSED_MARKS_MESSAGE)
        return redirect("final_results_offering_detail", pk=imp.offering_id)

    summary = imp.parsed_summary_json or {}
    if _roster_course_mismatch(imp.offering, summary):
        messages.error(request, ROSTER_COURSE_MISMATCH_MESSAGE)
        return redirect("final_results_import_preview", import_pk=imp.pk)

    try:
        n = replace_canonical_roster_from_import(imp)
    except ValueError as e:
        messages.error(request, str(e))
        return redirect("final_results_import_preview", import_pk=imp.pk)

    audit_final_results_offering(
        request.user,
        "FINAL_RESULTS_ROSTER_IMPORT_CONFIRMED",
        imp.offering,
        after={"import_id": imp.pk, "roster_student_count": n},
    )
    messages.success(request, f"Student list confirmed ({n} students).")
    sync_section_contributions(imp.offering)
    return redirect("final_results_offering_detail", pk=imp.offering_id)


def _mark_cell_warning_highlight(value_display: str) -> bool:
    """Visual-only: highlight empty or numeric zero for awareness (not absence logic)."""
    s = (value_display or "").strip()
    return s == "" or s == "0"


def _theory_mark_placeholder(field: str) -> str:
    if field in ("mid_mark", "final_exam_mark"):
        return "Leave empty if absence"
    return "—"


def _theory_component_defs_from_scheme(scheme: dict) -> list[dict]:
    """
    Return ordered active theory component defs:
    [{key, label, weight, field}]
    Labels match get_active_theory_components (single source of truth).
    """
    theory_items = ((scheme.get("components") or {}).get("theory") or {}).get("items") or {}
    out: list[dict] = []
    for comp in get_active_theory_components(scheme):
        cfg = theory_items.get(comp.key) or {}
        out.append(
            {
                "key": comp.key,
                "label": comp.label,
                "weight": int(cfg.get("weight") or 0),
                "field": cfg.get("field"),
            }
        )
    return out


def _lab_component_defs_from_scheme(scheme: dict) -> dict:
    lab = ((scheme.get("components") or {}).get("lab") or {})
    items = (lab.get("items") or {}) if isinstance(lab, dict) else {}
    lab_enabled = bool(scheme.get("lab_enabled")) and bool(lab.get("enabled"))
    act = items.get("lab_activity") or {}
    mid = items.get("lab_mid_assessment") or {}
    fin = items.get("lab_final_assessment") or {}
    try:
        activity_count = int(act.get("activity_count") or 0)
    except Exception:
        activity_count = 0
    return {
        "lab_enabled": lab_enabled,
        "lab_total_weight": int((items.get("lab_total") or {}).get("weight") or 0),
        "activity": {"enabled": bool(act.get("enabled")), "weight": int(act.get("weight") or 0), "count": activity_count},
        "mid": {"enabled": bool(mid.get("enabled")), "weight": int(mid.get("weight") or 0)},
        "final": {"enabled": bool(fin.get("enabled")), "weight": int(fin.get("weight") or 0)},
    }


def _lab_entry_staff_choices_json(offering: FinalResultsOffering, current_user) -> str:
    profiles = (
        StaffProfile.objects.select_related("user")
        .filter(user__is_active=True)
        .exclude(user_id=current_user.id)
        .order_by("name", "user__username")
    )
    choices = []
    for profile in profiles:
        label_bits = [profile.name or profile.user.get_full_name() or profile.user.username]
        if profile.designation:
            label_bits.append(profile.designation)
        if profile.email:
            label_bits.append(profile.email)
        choices.append(
            {
                "id": profile.user_id,
                "label": " · ".join([bit for bit in label_bits if bit]),
            }
        )
    return json.dumps(choices)


def _theory_entry_column_averages(render_rows: list[dict], components: list[dict]) -> list[str]:
    """Mean mark per theory component column (non-empty cells only). One entry per `components` column."""
    avgs: list[str] = []
    col_idx = 0
    for comp in components:
        field = (comp.get("field") or "").strip()
        if not field:
            avgs.append("—")
            continue
        vals: list[Decimal] = []
        for row in render_rows:
            cells = row.get("cells") or []
            if col_idx >= len(cells):
                continue
            s = (cells[col_idx].get("value") or "").strip()
            if not s:
                continue
            try:
                vals.append(Decimal(s))
            except Exception:
                continue
        col_idx += 1
        if not vals:
            avgs.append("—")
        else:
            total = sum(vals, Decimal("0"))
            avg = (total / Decimal(len(vals))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            avgs.append(str(avg))
    return avgs


def _post_touches_theory_row(post, roster_id: int, components: list[dict]) -> bool:
    if f"exam_status_{roster_id}" in post or f"status_remarks_{roster_id}" in post:
        return True
    for comp in components:
        field = comp.get("field") or ""
        if field and f"{field}_{roster_id}" in post:
            return True
    return False


def _post_touches_lab_row(post, roster_id: int, lab_cfg: dict) -> bool:
    if "activity_count" in post:
        return True
    if lab_cfg.get("mid", {}).get("enabled") and f"lab_mid_assessment_mark_{roster_id}" in post:
        return True
    if lab_cfg.get("final", {}).get("enabled") and f"lab_final_assessment_mark_{roster_id}" in post:
        return True
    if lab_cfg.get("activity", {}).get("enabled"):
        count = int(lab_cfg.get("activity", {}).get("count") or 0)
        for n in range(1, count + 1):
            if f"act_{roster_id}_{n}" in post:
                return True
    return False


def _section_contribution_status_note(user, offering: FinalResultsOffering) -> str:
    allowed = get_user_cga_allowed_sections(user, offering)
    if allowed is None or not allowed:
        return ""
    labels = []
    for section in sorted(allowed):
        contribution = get_section_contribution(offering, section)
        if contribution:
            labels.append(f"Section {section}: {contribution.status_display()}")
    if labels:
        return " · ".join(labels)
    return ""


@login_required
@require_POST
def final_results_section_submit(request, pk: int, section_label: str):
    offering = get_object_or_404(FinalResultsOffering.objects.select_related("source_cdp"), pk=pk)
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot access this Course Grade Analysis workspace.")
    sync_section_contributions(offering)
    if not user_may_submit_section_to_coordinator(request.user, offering, section_label):
        return HttpResponseForbidden("You cannot submit this section to the coordinator.")
    contribution = get_section_contribution(offering, section_label)
    if not contribution:
        messages.error(request, "Section contribution not found.")
        return redirect("final_results_offering_detail", pk=offering.pk)
    prev_status = contribution.status
    submit_section_to_coordinator(contribution=contribution)
    audit_final_results_offering(
        request.user,
        "FINAL_RESULTS_SECTION_SUBMITTED",
        offering,
        before={"section": contribution.section_label, "status": prev_status},
        after={"section": contribution.section_label, "status": contribution.status},
    )
    messages.success(request, f"Section {contribution.section_label} submitted to the course coordinator.")
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_POST
def final_results_section_confirm(request, pk: int, section_label: str):
    offering = get_object_or_404(FinalResultsOffering.objects.select_related("source_cdp"), pk=pk)
    if not user_may_review_section_contribution(request.user, offering, section_label):
        return HttpResponseForbidden("You cannot confirm this section.")
    sync_section_contributions(offering)
    contribution = get_section_contribution(offering, section_label)
    if not contribution:
        messages.error(request, "Section contribution not found.")
        return redirect("final_results_offering_detail", pk=offering.pk)
    note = (request.POST.get("coordinator_note") or "").strip()
    prev_status = contribution.status
    try:
        confirm_section_contribution(contribution=contribution, reviewer=request.user, note=note)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_results_offering_detail", pk=offering.pk)
    audit_final_results_offering(
        request.user,
        "FINAL_RESULTS_SECTION_CONFIRMED",
        offering,
        before={"section": contribution.section_label, "status": prev_status},
        after={"section": contribution.section_label, "status": contribution.status},
    )
    messages.success(request, f"Section {contribution.section_label} confirmed.")
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_POST
def final_results_section_return(request, pk: int, section_label: str):
    offering = get_object_or_404(FinalResultsOffering.objects.select_related("source_cdp"), pk=pk)
    if not user_may_review_section_contribution(request.user, offering, section_label):
        return HttpResponseForbidden("You cannot return this section.")
    sync_section_contributions(offering)
    contribution = get_section_contribution(offering, section_label)
    if not contribution:
        messages.error(request, "Section contribution not found.")
        return redirect("final_results_offering_detail", pk=offering.pk)
    note = (request.POST.get("return_note") or "").strip()
    if not note:
        messages.error(request, "Return note is required.")
        return redirect("final_results_offering_detail", pk=offering.pk)
    prev_status = contribution.status
    try:
        return_section_contribution(contribution=contribution, reviewer=request.user, note=note)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_results_offering_detail", pk=offering.pk)
    audit_final_results_offering(
        request.user,
        "FINAL_RESULTS_SECTION_RETURNED",
        offering,
        before={"section": contribution.section_label, "status": prev_status},
        after={"section": contribution.section_label, "status": contribution.status, "note": note},
    )
    messages.success(request, f"Section {contribution.section_label} returned to the lecturer.")
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_http_methods(["GET", "POST"])
def final_results_theory_entry(request, pk: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related("course", "source_cdp"),
        pk=pk,
    )
    if not user_may_access_marks_entry(request.user, offering):
        return HttpResponseForbidden("You cannot enter marks for this course.")

    sync_section_contributions(offering)
    section_scoped = get_user_cga_allowed_sections(request.user, offering) is not None
    section_status_note = _section_contribution_status_note(request.user, offering)

    scheme = ensure_assessment_scheme(offering)
    components = _theory_component_defs_from_scheme(scheme)

    # Ensure mark records exist for all roster students (idempotent).
    roster_qs = (
        offering.roster_entries.select_related("theory_marks")
        .order_by("section_number", "student_number", "id")
    )
    ensure_blank_mark_records_for_offering(offering)

    errors: dict[str, str] = {}
    tampered = False

    if request.method == "POST":
        # All-or-nothing save so staff don't get partial silent saves.
        to_update: list[FinalResultsTheoryMark] = []
        for r in roster_qs:
            editable = user_may_edit_marks_for_roster_entry(request.user, offering, r)
            if not editable:
                if _post_touches_theory_row(request.POST, r.id, components):
                    tampered = True
                continue
            tm = getattr(r, "theory_marks", None)
            if not tm:
                tm = FinalResultsTheoryMark(roster_entry=r)
            for comp in components:
                field = comp["field"]
                if not field:
                    continue
                max_allowed = comp["weight"]
                input_name = f"{field}_{r.id}"
                raw = (request.POST.get(input_name) or "").strip()
                if raw == "":
                    setattr(tm, field, None)
                    continue
                try:
                    val = Decimal(raw)
                except (InvalidOperation, ValueError):
                    errors[input_name] = "Enter a number."
                    continue
                if val < 0:
                    errors[input_name] = "Must be ≥ 0."
                    continue
                if val > Decimal(str(max_allowed)):
                    errors[input_name] = f"Must be ≤ {max_allowed}."
                    continue
                setattr(tm, field, val)
            status_input = f"exam_status_{r.id}"
            remarks_input = f"status_remarks_{r.id}"
            if status_input in request.POST:
                tm.exam_status = valid_exam_status(request.POST.get(status_input))
            if remarks_input in request.POST:
                tm.status_remarks = (request.POST.get(remarks_input) or "").strip()
            to_update.append(tm)

        if tampered:
            messages.error(request, "You can only enter marks for your assigned section(s).")
        if errors:
            messages.error(request, "Please correct the highlighted marks and save again.")
        elif to_update:
            roster_list = list(roster_qs)
            existing_ids = set(
                FinalResultsTheoryMark.objects.filter(roster_entry_id__in=[r.id for r in roster_list]).values_list(
                    "roster_entry_id", flat=True
                )
            )
            to_create = [tm for tm in to_update if tm.roster_entry_id not in existing_ids]
            to_save = [tm for tm in to_update if tm.roster_entry_id in existing_ids]
            if to_create:
                FinalResultsTheoryMark.objects.bulk_create(to_create)
            for tm in to_save:
                tm.save()
            messages.success(request, "Theory marks saved.")
            return redirect("final_results_theory_entry", pk=offering.pk)

    # Build render rows with values per active field (templates can't dynamic-attr safely).
    roster_list = list(roster_qs)
    render_rows: list[dict] = []
    for r in roster_list:
        editable = user_may_edit_marks_for_roster_entry(request.user, offering, r)
        tm = getattr(r, "theory_marks", None)
        cells: list[dict] = []
        for comp in components:
            field = comp.get("field") or ""
            if not field:
                continue
            input_name = f"{field}_{r.id}"
            v = getattr(tm, field, None) if tm else None
            value_str = "" if v is None else str(v)
            cells.append(
                {
                    "field": field,
                    "input_name": input_name,
                    "value": value_str,
                    "error": errors.get(input_name, ""),
                    "placeholder": _theory_mark_placeholder(field),
                    "mark_warning": _mark_cell_warning_highlight(value_str),
                    "editable": editable,
                }
            )
        render_rows.append(
            {
                "r": r,
                "cells": cells,
                "editable": editable,
                "exam_status": tm.exam_status if tm else FinalResultsTheoryMark.EXAM_STATUS_TOOK_EXAM,
                "status_remarks": (tm.status_remarks if tm else "") or "",
            }
        )
    editable_rows = [row for row in render_rows if row["editable"]]
    column_averages = _theory_entry_column_averages(editable_rows or render_rows, components)
    return render(
        request,
        "final_results/theory_entry.html",
        {
            "offering": offering,
            "scheme": scheme,
            "components": components,
            "rows": render_rows,
            "errors": errors,
            "theory_total_weight": sum(comp["weight"] for comp in components),
            "column_averages": column_averages,
            "section_scoped": section_scoped,
            "section_status_note": section_status_note,
            "exam_status_choices": FinalResultsTheoryMark.EXAM_STATUS_CHOICES,
        },
    )


def _final_results_lab_entry_page(request, *, offering: FinalResultsOffering, task: Task | None = None):
    can_manage = user_may_manage_offering(request.user, offering)
    via_task = bool(task)
    section_scoped = False
    section_status_note = ""

    if via_task:
        if not user_may_edit_lab_marks_via_task(request.user, offering, task):
            return HttpResponseForbidden("You cannot enter marks for this course.")
    elif not user_may_access_marks_entry(request.user, offering, task=task):
        return HttpResponseForbidden("You cannot enter marks for this course.")
    else:
        sync_section_contributions(offering)
        section_scoped = get_user_cga_allowed_sections(request.user, offering) is not None and not via_task
        section_status_note = _section_contribution_status_note(request.user, offering)

    task_request = None
    if task is not None and not can_manage:
        task_request = mark_lab_entry_request_opened(task=task, user=request.user)

    scheme = ensure_assessment_scheme(offering)
    lab_cfg = _lab_component_defs_from_scheme(scheme)
    activity_numbers = list(range(1, lab_cfg["activity"]["count"] + 1))
    all_activity_numbers = list(range(1, MAX_LAB_ACTIVITY_COUNT + 1))

    ensure_blank_mark_records_for_offering(offering)

    roster_qs = (
        offering.roster_entries.select_related("lab_marks")
        .order_by("section_number", "student_number", "id")
    )
    roster = list(roster_qs)

    if not lab_cfg["lab_enabled"]:
        return render(
            request,
            "final_results/lab_entry.html",
            {
                "offering": offering,
                "scheme": scheme,
                "lab_cfg": lab_cfg,
                "rows": [],
                "errors": {},
                "activity_numbers": activity_numbers,
                "all_activity_numbers": all_activity_numbers,
                "max_activity_slots": MAX_LAB_ACTIVITY_COUNT,
                "can_send_lab_entry_request": False,
                "staff_choices_json": "[]",
                "active_lab_entry_request": None,
                "lab_entry_task": task,
                "lab_entry_request": task_request,
                "via_task": via_task,
                "section_scoped": section_scoped,
                "section_status_note": section_status_note,
            },
        )

    errors: dict[str, str] = {}
    tampered = False

    if request.method == "POST":
        if lab_cfg["activity"]["enabled"] and can_manage:
            try:
                requested_activity_count = int((request.POST.get("activity_count") or lab_cfg["activity"]["count"]))
            except (TypeError, ValueError):
                requested_activity_count = lab_cfg["activity"]["count"]
            set_lab_activity_count(offering, requested_activity_count)
            scheme = ensure_assessment_scheme(offering)
            lab_cfg = _lab_component_defs_from_scheme(scheme)
            activity_numbers = list(range(1, lab_cfg["activity"]["count"] + 1))

        # Per-component maxima come straight from the persisted assessment scheme.
        act_max = Decimal(str(lab_cfg["activity"]["weight"] or 0))
        mid_max = Decimal(str(lab_cfg["mid"]["weight"] or 0))
        final_max = Decimal(str(lab_cfg["final"]["weight"] or 0))
        lab_total_weight = Decimal(str(lab_cfg["lab_total_weight"] or 0))

        # Collect intended updates; all-or-nothing like theory entry.
        lab_marks_to_save: list[FinalResultsLabMark] = []
        activity_updates: list[tuple[int, int, Decimal | None]] = []
        for r in roster:
            editable = user_may_edit_marks_for_roster_entry(
                request.user,
                offering,
                r,
                via_lab_task=via_task,
            )
            if not editable:
                if _post_touches_lab_row(request.POST, r.id, lab_cfg):
                    tampered = True
                continue
            lm = getattr(r, "lab_marks", None)
            if not lm:
                lm = FinalResultsLabMark(roster_entry=r)

            row_has_error = False
            row_activity_values: list[Decimal] = []
            row_mid_value: Decimal | None = None
            row_final_value: Decimal | None = None

            # Mid/final assessment on LabMark (if enabled)
            if lab_cfg["mid"]["enabled"]:
                name = f"lab_mid_assessment_mark_{r.id}"
                raw = (request.POST.get(name) or "").strip()
                if raw == "":
                    lm.lab_mid_assessment_mark = None
                else:
                    try:
                        val = Decimal(raw)
                    except (InvalidOperation, ValueError):
                        errors[name] = "Enter a number."
                        row_has_error = True
                    else:
                        if val < 0 or val > mid_max:
                            errors[name] = f"Lab mid assessment must be between 0 and {mid_max:f}."
                            row_has_error = True
                        else:
                            lm.lab_mid_assessment_mark = val
                            row_mid_value = val

            if lab_cfg["final"]["enabled"]:
                name = f"lab_final_assessment_mark_{r.id}"
                raw = (request.POST.get(name) or "").strip()
                if raw == "":
                    lm.lab_final_assessment_mark = None
                else:
                    try:
                        val = Decimal(raw)
                    except (InvalidOperation, ValueError):
                        errors[name] = "Enter a number."
                        row_has_error = True
                    else:
                        if val < 0 or val > final_max:
                            errors[name] = f"Lab final assessment must be between 0 and {final_max:f}."
                            row_has_error = True
                        else:
                            lm.lab_final_assessment_mark = val
                            row_final_value = val

            lab_marks_to_save.append(lm)

            # Activities (child rows) if enabled
            if lab_cfg["activity"]["enabled"] and lab_cfg["activity"]["count"] > 0:
                for n in range(1, lab_cfg["activity"]["count"] + 1):
                    name = f"act_{r.id}_{n}"
                    raw = (request.POST.get(name) or "").strip()
                    if raw == "":
                        activity_updates.append((r.id, n, None))
                        continue
                    try:
                        val = Decimal(raw)
                    except (InvalidOperation, ValueError):
                        errors[name] = "Enter a number."
                        row_has_error = True
                        continue
                    if val < 0 or val > act_max:
                        errors[name] = f"Activity {n} must be between 0 and {act_max:f}."
                        row_has_error = True
                        continue
                    activity_updates.append((r.id, n, val))
                    row_activity_values.append(val)

            # Defensive guard: even with each component in range, a misconfigured scheme
            # must never let the computed lab total exceed the configured lab weight.
            if not row_has_error and lab_total_weight > 0:
                row_total = Decimal("0")
                if row_activity_values:
                    row_total += sum(row_activity_values, Decimal("0")) / Decimal(len(row_activity_values))
                if row_mid_value is not None:
                    row_total += row_mid_value
                if row_final_value is not None:
                    row_total += row_final_value
                if row_total > lab_total_weight:
                    errors[f"lab_total_{r.id}"] = f"Lab total cannot exceed {lab_total_weight:f}."

        if tampered:
            messages.error(request, "You can only enter marks for your assigned section(s).")
        if errors:
            messages.error(request, "Please correct the highlighted marks and save again.")
            for key, msg in errors.items():
                if key.startswith("lab_total_"):
                    messages.error(request, msg)
        elif lab_marks_to_save or activity_updates:
            # Persist LabMark rows (create missing / update existing)
            existing_ids = set(
                FinalResultsLabMark.objects.filter(roster_entry_id__in=[r.id for r in roster]).values_list(
                    "roster_entry_id", flat=True
                )
            )
            to_create = [lm for lm in lab_marks_to_save if lm.roster_entry_id not in existing_ids]
            to_save = [lm for lm in lab_marks_to_save if lm.roster_entry_id in existing_ids]
            if to_create:
                FinalResultsLabMark.objects.bulk_create(to_create)
            for lm in to_save:
                lm.save()

            # Persist activities via upsert-by-(lab_mark, activity_no)
            # Need lab_mark ids: query again by roster entry.
            lab_mark_by_roster = {
                lm.roster_entry_id: lm.id
                for lm in FinalResultsLabMark.objects.filter(roster_entry_id__in=[r.id for r in roster]).only(
                    "id", "roster_entry_id"
                )
            }
            pairs = []
            for roster_entry_id, activity_no, val in activity_updates:
                lm_id = lab_mark_by_roster.get(roster_entry_id)
                if not lm_id:
                    continue
                pairs.append((lm_id, activity_no, val))
            if pairs:
                existing = {
                    (x.lab_mark_id, x.activity_no): x
                    for x in FinalResultsLabActivityMark.objects.filter(
                        lab_mark_id__in=[p[0] for p in pairs]
                    ).only("id", "lab_mark_id", "activity_no", "mark")
                }
                to_create_act: list[FinalResultsLabActivityMark] = []
                to_update_act: list[FinalResultsLabActivityMark] = []
                for lm_id, activity_no, val in pairs:
                    key = (lm_id, activity_no)
                    obj = existing.get(key)
                    if not obj:
                        to_create_act.append(FinalResultsLabActivityMark(lab_mark_id=lm_id, activity_no=activity_no, mark=val))
                    else:
                        obj.mark = val
                        to_update_act.append(obj)
                if to_create_act:
                    FinalResultsLabActivityMark.objects.bulk_create(to_create_act)
                if to_update_act:
                    FinalResultsLabActivityMark.objects.bulk_update(to_update_act, ["mark"])

            if task is not None and request.POST.get("submit_lab_entries"):
                complete_lab_entry_request(task=task, user=request.user)
                messages.success(request, "Lab entries submitted back to the requester.")
                return redirect("dashboard_home")

            if task is not None and task_request and task_request.status == FinalResultsLabEntryRequest.STATUS_SENT:
                mark_lab_entry_request_opened(task=task, user=request.user)

            messages.success(request, "Lab marks saved.")
            if task is not None:
                return redirect("final_results_lab_entry_task", task_id=task.id)
            return redirect("final_results_lab_entry", pk=offering.pk)

    # Build render rows
    lab_mark_ids = list(
        FinalResultsLabMark.objects.filter(roster_entry_id__in=[r.id for r in roster]).values_list("id", flat=True)
    )
    act_map: dict[tuple[int, int], str] = {}
    if lab_cfg["activity"]["enabled"] and lab_mark_ids:
        for a in FinalResultsLabActivityMark.objects.filter(lab_mark_id__in=lab_mark_ids).only("lab_mark_id", "activity_no", "mark"):
            act_map[(a.lab_mark_id, a.activity_no)] = "" if a.mark is None else str(a.mark)

    render_rows: list[dict] = []
    for r in roster:
        editable = user_may_edit_marks_for_roster_entry(
            request.user,
            offering,
            r,
            via_lab_task=via_task,
        )
        lm = getattr(r, "lab_marks", None)
        lm_id = lm.id if lm else None
        activity_cells: list[dict] = []
        if lab_cfg["activity"]["enabled"]:
            for n in all_activity_numbers:
                name = f"act_{r.id}_{n}"
                act_val = act_map.get((lm_id, n), "") if lm_id else ""
                activity_cells.append(
                    {
                        "activity_no": n,
                        "input_name": name,
                        "value": act_val,
                        "error": errors.get(name, ""),
                        "mark_warning": _mark_cell_warning_highlight(act_val),
                        "editable": editable,
                    }
                )
        assessment_cells: list[dict] = []
        if lab_cfg["mid"]["enabled"]:
            name = f"lab_mid_assessment_mark_{r.id}"
            v = getattr(lm, "lab_mid_assessment_mark", None) if lm else None
            mid_s = "" if v is None else str(v)
            assessment_cells.append(
                {
                    "input_name": name,
                    "value": mid_s,
                    "error": errors.get(name, ""),
                    "kind": "mid",
                    "mark_warning": _mark_cell_warning_highlight(mid_s),
                    "editable": editable,
                }
            )
        if lab_cfg["final"]["enabled"]:
            name = f"lab_final_assessment_mark_{r.id}"
            v = getattr(lm, "lab_final_assessment_mark", None) if lm else None
            fin_s = "" if v is None else str(v)
            assessment_cells.append(
                {
                    "input_name": name,
                    "value": fin_s,
                    "error": errors.get(name, ""),
                    "kind": "final",
                    "mark_warning": _mark_cell_warning_highlight(fin_s),
                    "editable": editable,
                }
            )
        render_rows.append(
            {
                "r": r,
                "activity_cells": activity_cells,
                "assessment_cells": assessment_cells,
                "editable": editable,
            }
        )

    return render(
        request,
        "final_results/lab_entry.html",
        {
            "offering": offering,
            "scheme": scheme,
            "lab_cfg": lab_cfg,
            "rows": render_rows,
            "errors": errors,
            "activity_numbers": activity_numbers,
            "all_activity_numbers": all_activity_numbers,
            "max_activity_slots": MAX_LAB_ACTIVITY_COUNT,
            "can_send_lab_entry_request": can_manage,
            "staff_choices_json": _lab_entry_staff_choices_json(offering, request.user) if can_manage else "[]",
            "active_lab_entry_request": active_lab_entry_requests_for_offering(offering).select_related("assigned_to").first() if can_manage else None,
            "lab_entry_task": task,
            "lab_entry_request": task_request,
            "via_task": via_task,
            "section_scoped": section_scoped,
            "section_status_note": section_status_note,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def final_results_lab_entry(request, pk: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related("course"),
        pk=pk,
    )
    return _final_results_lab_entry_page(request, offering=offering)


@login_required
@require_http_methods(["GET", "POST"])
def final_results_lab_entry_task(request, task_id: int):
    task = get_object_or_404(
        Task.objects.select_related("workflow", "assigned_to", "final_results_lab_entry_request__offering", "final_results_lab_entry_request__offering__course"),
        pk=task_id,
        task_type="FINAL_RESULTS_LAB_ENTRY",
    )
    req = getattr(task, "final_results_lab_entry_request", None)
    if not req:
        return HttpResponseForbidden("This task is not linked to a lab-entry request.")
    return _final_results_lab_entry_page(request, offering=req.offering, task=task)


@login_required
@require_POST
def final_results_lab_entry_request_create(request, pk: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related("course", "workflow"),
        pk=pk,
    )
    if not user_may_manage_offering(request.user, offering):
        return HttpResponseForbidden("You cannot send lab-entry requests for this course.")

    assignee_id = (request.POST.get("assignee_id") or "").strip()
    if not assignee_id:
        messages.error(request, "Select a staff member before sending the lab-entry request.")
        return redirect("final_results_lab_entry", pk=offering.pk)

    assignee_profile = get_object_or_404(
        StaffProfile.objects.select_related("user"),
        user_id=assignee_id,
    )
    try:
        create_lab_entry_request(
            offering=offering,
            requested_by=request.user,
            assigned_to=assignee_profile.user,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            f"Lab-entry task sent to {assignee_profile.name or assignee_profile.user.get_full_name() or assignee_profile.user.username}.",
        )
    return redirect("final_results_lab_entry", pk=offering.pk)


@login_required
@require_http_methods(["GET", "HEAD"])
def final_results_grade_justification_summary(request):
    if not user_may_view_grade_justification_summary(request.user):
        return HttpResponseForbidden("You cannot access the grade justification summary.")
    base = FinalResultsOffering.objects.select_related(
        "course", "created_by", "grade_justification_updated_by"
    ).order_by("-grade_justification_updated_at", "-updated_at")
    if request.user.is_superuser:
        qs = base
    else:
        allowed = get_allowed_course_codes_for_user(request.user)
        qs = base.filter(course__code__in=allowed) if allowed else base.none()

    rows: list[dict] = []
    for o in qs:
        m = compute_grade_justification_metrics(o)
        if not offering_matches_grade_justification_summary_row(o, metrics=m):
            continue
        rows.append(
            {
                "offering": o,
                "metrics": m,
                "coordinator_display": get_course_coordinator_display_name(o),
                "lecturer_display": get_course_lecturer_names_display(o).replace("\n", ", "),
            }
        )
    return render(
        request,
        "final_results/grade_justification_summary.html",
        {"rows": rows},
    )


@login_required
@require_POST
def final_results_grade_justification_save(request, pk: int):
    offering = get_object_or_404(FinalResultsOffering.objects.select_related("course"), pk=pk)
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot view this Course Grade Analysis workspace.")
    if not user_may_manage_offering(request.user, offering):
        return HttpResponseForbidden("You cannot edit grade justifications for this offering.")
    form = FinalResultsGradeJustificationForm(request.POST, instance=offering)
    if not form.is_valid():
        for _f, errs in form.errors.items():
            for err in errs:
                messages.error(request, err)
        return redirect("final_results_offering_detail", pk=offering.pk)
    inst = form.save(commit=False)
    m = compute_grade_justification_metrics(offering)
    if m.get("evaluated"):
        inst.high_a_percentage = m.get("high_a_percentage")
        inst.fail_percentage = m.get("fail_percentage")
    else:
        inst.high_a_percentage = None
        inst.fail_percentage = None
    inst.grade_justification_updated_by = request.user
    inst.grade_justification_updated_at = timezone.now()
    inst.save(
        update_fields=[
            "high_a_justification",
            "fail_justification",
            "high_a_percentage",
            "fail_percentage",
            "grade_justification_updated_by",
            "grade_justification_updated_at",
            "updated_at",
        ]
    )
    messages.success(request, "Grade distribution justifications saved.")
    return redirect("final_results_offering_detail", pk=offering.pk)


def _store_export_artifact(*, request_user, offering: FinalResultsOffering, export_obj) -> None:
    Artifact.objects.create(
        artifact_type=export_obj.artifact_type,
        workflow=offering.workflow,
        uploaded_by=request_user,
        file=ContentFile(export_obj.body, name=export_obj.filename),
        original_name=export_obj.filename,
        metadata={
            "final_results_offering_id": offering.pk,
            "final_results_export_kind": export_obj.kind,
        },
    )


@login_required
@require_http_methods(["GET", "HEAD"])
def final_results_export_theory_marks_entry(request, pk: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related("course", "workflow"),
        pk=pk,
    )
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot export results for this course.")

    export_obj = build_theory_marks_entry_export(offering)
    _store_export_artifact(request_user=request.user, offering=offering, export_obj=export_obj)
    response = HttpResponse(export_obj.body, content_type=export_obj.content_type)
    response["Content-Disposition"] = f'attachment; filename="{export_obj.filename}"'
    return response


@login_required
@require_http_methods(["GET", "HEAD"])
def final_results_export_merged_report(request, pk: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related("course", "workflow"),
        pk=pk,
    )
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot export results for this course.")

    export_obj = build_merged_report_export(offering)
    _store_export_artifact(request_user=request.user, offering=offering, export_obj=export_obj)
    response = HttpResponse(export_obj.body, content_type=export_obj.content_type)
    response["Content-Disposition"] = f'attachment; filename="{export_obj.filename}"'
    return response


@login_required
@require_http_methods(["GET", "HEAD"])
def final_results_export_merged_report_docx(request, pk: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related(
            "course",
            "workflow",
            "lecturer_signed_by",
            "ac_verified_by",
            "pc_signed_by",
            "hou_approved_by",
        ),
        pk=pk,
    )
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot export results for this course.")
    template_path = resolve_official_smr_template_path()
    if template_path is None:
        messages.error(
            request,
            "Official Student Marks Report template is not available on this server. "
            "Contact your administrator.",
        )
        return redirect("final_results_offering_detail", pk=offering.pk)
    ctx = build_student_marks_report_context(offering)["docx"]
    body = render_student_marks_report_docx(
        template_path=template_path,
        context=ctx,
        offering=offering,
    )
    safe = "".join(ch if ch.isalnum() else "_" for ch in offering.course.code)
    filename = f"STUDENT_MARKS_REPORT_{safe}_{offering.academic_year}_{offering.semester}.docx"
    response = HttpResponse(
        body,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
@require_http_methods(["GET", "HEAD"])
def final_results_export_student_marks_list_docx(request, pk: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related("course", "workflow"),
        pk=pk,
    )
    if not user_may_view_offering(request.user, offering):
        return HttpResponseForbidden("You cannot export results for this course.")
    if not offering.roster_entries.exists():
        return HttpResponseForbidden("Student marks list is not available until a roster is confirmed.")

    export_obj = build_student_marks_list_export(offering)
    _store_export_artifact(request_user=request.user, offering=offering, export_obj=export_obj)
    response = HttpResponse(export_obj.body, content_type=export_obj.content_type)
    response["Content-Disposition"] = f'attachment; filename="{export_obj.filename}"'
    return response


def _sorted_comparison_rows(rows: list[dict]) -> list[dict]:
    def _sort_key(row: dict):
        section = str(row.get("section") or "")
        if section.isdigit():
            section_key: tuple[int, str | int] = (0, int(section))
        else:
            section_key = (1, section)
        return (section_key, str(row.get("student_number") or ""))

    return sorted(rows or [], key=_sort_key)


@login_required
@require_http_methods(["GET", "HEAD"])
def final_results_cims_verification_detail(request, pk: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related("course", "workflow"),
        pk=pk,
    )
    if offering.approval_status != FinalResultsOffering.APPROVAL_APPROVED:
        return HttpResponseForbidden(
            "CIMS marks verification is available after course grades are approved."
        )
    if not user_may_view_cims_verification(request.user, offering):
        return HttpResponseForbidden("You cannot view CIMS marks verification for this offering.")

    packages = ensure_cims_packages_for_offering(offering)
    for package in packages:
        if package.handler_id == request.user.id and user_may_view_cims_package(request.user, package):
            return redirect(
                "final_results_cims_package_detail",
                pk=offering.pk,
                package_id=package.pk,
            )

    messages.info(
        request,
        "CIMS verification is now completed from handler verification packages on the offering page.",
    )
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_POST
def final_results_cims_verification_upload(request, pk: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related("course", "workflow"),
        pk=pk,
    )
    if offering.approval_status != FinalResultsOffering.APPROVAL_APPROVED:
        return HttpResponseForbidden(
            "CIMS marks verification is available after course grades are approved."
        )
    if not user_may_view_cims_verification(request.user, offering):
        return HttpResponseForbidden("You cannot upload CIMS marks for this offering.")

    packages = ensure_cims_packages_for_offering(offering)
    user_package = next((package for package in packages if package.handler_id == request.user.id), None)
    if user_package and user_may_upload_cims_pdf_to_package(request.user, user_package):
        messages.info(
            request,
            "CIMS verification is now completed from your verification package.",
        )
        return redirect(
            "final_results_cims_package_detail",
            pk=offering.pk,
            package_id=user_package.pk,
        )

    messages.error(
        request,
        "CIMS verification is now completed from handler verification packages. "
        "Open your package from the offering page to upload PDFs.",
    )
    return redirect("final_results_offering_detail", pk=offering.pk)


@login_required
@require_http_methods(["GET", "HEAD"])
def final_results_cims_package_detail(request, pk: int, package_id: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related("course", "workflow"),
        pk=pk,
    )
    if offering.approval_status != FinalResultsOffering.APPROVAL_APPROVED:
        return HttpResponseForbidden(
            "CIMS marks verification is available after course grades are approved."
        )
    package = get_object_or_404(
        FinalResultsCimsVerificationPackage.objects.select_related(
            "handler",
            "offering__course",
            "submitted_to_ac_head_by",
        ),
        pk=package_id,
        offering=offering,
    )
    if not user_may_view_cims_package(request.user, package):
        return HttpResponseForbidden("You cannot view this CIMS verification package.")

    uploads = list(
        package.uploads.select_related("uploaded_by", "uploaded_artifact").order_by("-uploaded_at", "-id")
    )
    comparison_summary = package.comparison_summary_json if isinstance(package.comparison_summary_json, dict) else {}
    comparison_rows = [
        {**row, "status_badge": cims_comparison_status_badge_variant(row.get("status") or "")}
        for row in _sorted_comparison_rows(package.comparison_rows_json)
    ]
    can_upload = user_may_upload_cims_pdf_to_package(request.user, package)
    can_submit = user_may_submit_cims_package_to_ac_head(request.user, package)
    is_ac_head_read_only = (
        package.status == FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD
        and user_is_cims_ac_head_for_offering(request.user, offering)
        and not can_upload
        and not can_submit
    )
    return render(
        request,
        "final_results/cims_package_detail.html",
        {
            "offering": offering,
            "package": package,
            "handler_display": package.handler.get_full_name() or package.handler.username,
            "uploads": uploads,
            "comparison_summary": comparison_summary,
            "comparison_rows": comparison_rows,
            "can_upload_cims_pdf": can_upload,
            "can_submit_cims_package": can_submit,
            "upload_form": CimsMarksPdfUploadForm() if can_upload else None,
            "package_status_badge": cims_package_status_badge_variant(package.status),
            "is_submitted_to_ac_head": package.status == FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD,
            "is_ac_head_read_only": is_ac_head_read_only,
        },
    )


@login_required
@require_POST
def final_results_cims_package_upload(request, pk: int, package_id: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related("course", "workflow"),
        pk=pk,
    )
    if offering.approval_status != FinalResultsOffering.APPROVAL_APPROVED:
        return HttpResponseForbidden(
            "CIMS marks verification is available after course grades are approved."
        )
    package = get_object_or_404(
        FinalResultsCimsVerificationPackage.objects.select_related("handler", "offering"),
        pk=package_id,
        offering=offering,
    )
    if not user_may_upload_cims_pdf_to_package(request.user, package):
        return HttpResponseForbidden("You cannot upload CIMS marks for this package.")

    form = CimsMarksPdfUploadForm(request.POST, request.FILES)
    if not form.is_valid():
        for err in form.errors.get("pdf_file", ["Invalid file."]):
            messages.error(request, err)
        return redirect(
            "final_results_cims_package_detail",
            pk=offering.pk,
            package_id=package.pk,
        )

    pdf = form.cleaned_data["pdf_file"]
    upload, package = upload_cims_pdf_to_package(
        package=package,
        pdf_file=pdf,
        uploaded_by=request.user,
        actor=request.user,
    )
    if upload.parse_status == FinalResultsCimsVerification.PARSE_FAILED:
        messages.error(request, f"CIMS PDF uploaded but parsing failed: {upload.parse_error}")
    else:
        messages.success(
            request,
            f"CIMS PDF uploaded for section {upload.parsed_section or '—'}. Package status: {package.get_status_display()}.",
        )
    return redirect(
        "final_results_cims_package_detail",
        pk=offering.pk,
        package_id=package.pk,
    )


@login_required
@require_POST
def final_results_cims_package_submit(request, pk: int, package_id: int):
    offering = get_object_or_404(
        FinalResultsOffering.objects.select_related("course", "workflow"),
        pk=pk,
    )
    if offering.approval_status != FinalResultsOffering.APPROVAL_APPROVED:
        return HttpResponseForbidden(
            "CIMS marks verification is available after course grades are approved."
        )
    package = get_object_or_404(
        FinalResultsCimsVerificationPackage.objects.select_related("handler", "offering"),
        pk=package_id,
        offering=offering,
    )
    if not user_may_submit_cims_package_to_ac_head(request.user, package):
        return HttpResponseForbidden("You cannot submit this CIMS verification package to AC Head.")

    try:
        submit_cims_package_to_ac_head(package, request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(
            "final_results_cims_package_detail",
            pk=offering.pk,
            package_id=package.pk,
        )

    messages.success(request, "CIMS verification package submitted to AC Head.")
    return redirect(
        "final_results_cims_package_detail",
        pk=offering.pk,
        package_id=package.pk,
    )
