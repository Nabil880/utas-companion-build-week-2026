"""Central AuditLog writer and branch-scope resolution (BS-2A)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.utas_branches import branch_from_config_value
from apps.workflows.models import AuditLog


@dataclass(frozen=True)
class AuditScopeSnapshot:
    branch: str = ""
    unit: str = ""
    department: str = ""
    course_code: str = ""
    specialization: str = ""


def _blank_scope() -> AuditScopeSnapshot:
    return AuditScopeSnapshot()


def _scope_from_course(course) -> AuditScopeSnapshot:
    if course is None:
        return _blank_scope()
    return AuditScopeSnapshot(
        course_code=(getattr(course, "code", None) or "").strip(),
        unit=(getattr(course, "unit", None) or "").strip(),
        department=(getattr(course, "department", None) or "").strip(),
        specialization=(getattr(course, "specialization", None) or "").strip(),
    )


def _course_org_fields_when_branch_aligned(course, delivery_branch: str) -> AuditScopeSnapshot:
    """Unit/dept/spec from catalog course only when delivery branch aligns with course.branch."""
    if course is None:
        return _blank_scope()
    course_code = (getattr(course, "code", None) or "").strip()
    if not course_code:
        return _blank_scope()
    branch = normalize_branch_value(delivery_branch)
    if branch:
        course_branch = normalize_branch_value(getattr(course, "branch", None))
        if not course_branch or not branches_equivalent(branch, course_branch):
            return AuditScopeSnapshot(course_code=course_code)
    else:
        return AuditScopeSnapshot(course_code=course_code)
    return _scope_from_course(course)


def _final_results_offering_branch(offering, *, profile_fallback: bool = True) -> str:
    """Campus branch: offering branch first; optional legacy creator profile fallback."""
    branch = (getattr(offering, "branch", None) or "").strip()
    if branch:
        return branch
    if not profile_fallback:
        return ""
    from apps.accounts.models import StaffProfile

    initiator_profile = StaffProfile.objects.filter(user_id=offering.created_by_id).first()
    return (getattr(initiator_profile, "branch", None) or "").strip()


def _course_audit_delivery_branch(req, *, profile_fallback: bool = True) -> str:
    b = (req.branch or "").strip()
    if b:
        return b
    doc = req.cdp_document
    if doc is not None:
        cdp_branch = (getattr(doc, "branch", None) or "").strip()
        if cdp_branch:
            return cdp_branch
    if not profile_fallback:
        return ""
    creator = getattr(req, "created_by", None)
    profile = getattr(creator, "staff_profile", None) if creator is not None else None
    if profile is not None:
        return (getattr(profile, "branch", None) or "").strip()
    return ""


def _resolve_course_offering(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.course_workspace.models import CourseOffering

    try:
        offering = CourseOffering.objects.select_related("course").get(pk=entity_id)
    except (CourseOffering.DoesNotExist, ValueError, TypeError):
        return _blank_scope()
    return AuditScopeSnapshot(
        branch=normalize_branch_value(offering.branch),
        unit=(offering.unit or "").strip(),
        department=(offering.department or "").strip(),
        course_code=(offering.course.code if offering.course_id else "").strip(),
        specialization=(offering.specialization or "").strip(),
    )


def _resolve_course_staff_assignment(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.course_workspace.models import CourseStaffAssignment

    try:
        assignment = CourseStaffAssignment.objects.select_related(
            "offering",
            "offering__course",
        ).get(pk=entity_id)
    except (CourseStaffAssignment.DoesNotExist, ValueError, TypeError):
        return _blank_scope()
    offering = assignment.offering
    return AuditScopeSnapshot(
        branch=normalize_branch_value(offering.branch),
        unit=(offering.unit or "").strip(),
        department=(offering.department or "").strip(),
        course_code=(offering.course.code if offering.course_id else "").strip(),
        specialization=(offering.specialization or "").strip(),
    )


def _resolve_course_term_archive_request(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.course_workspace.models import CourseTermArchiveRequest

    try:
        req = CourseTermArchiveRequest.objects.get(pk=entity_id)
    except (CourseTermArchiveRequest.DoesNotExist, ValueError, TypeError):
        return _blank_scope()
    return AuditScopeSnapshot(
        branch=normalize_branch_value(req.branch),
        unit=(req.unit or "").strip(),
        department="",
        course_code="",
        specialization="",
    )


def _resolve_staff_semester_timetable(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.course_workspace.models import StaffSemesterTimetable

    try:
        tt = StaffSemesterTimetable.objects.get(pk=entity_id)
    except (StaffSemesterTimetable.DoesNotExist, ValueError, TypeError):
        return _blank_scope()
    return AuditScopeSnapshot(
        branch=normalize_branch_value(tt.branch),
        unit=(tt.unit or "").strip(),
        department="",
        course_code="",
        specialization=(tt.specialization or "").strip(),
    )


def _resolve_course_file_audit(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.course_workspace.models import CourseFileAudit

    try:
        audit = CourseFileAudit.objects.select_related("course").get(pk=entity_id)
    except (CourseFileAudit.DoesNotExist, ValueError, TypeError):
        return _blank_scope()
    return AuditScopeSnapshot(
        branch=normalize_branch_value(audit.branch),
        unit=(audit.unit or "").strip(),
        department="",
        course_code=(audit.course.code if audit.course_id else "").strip(),
        specialization=(audit.specialization or "").strip(),
    )


def _resolve_course_elearning_verification(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.course_workspace.models import CourseElearningVerification

    try:
        verification = CourseElearningVerification.objects.select_related("course").get(pk=entity_id)
    except (CourseElearningVerification.DoesNotExist, ValueError, TypeError):
        return _blank_scope()
    return AuditScopeSnapshot(
        branch=normalize_branch_value(verification.branch),
        unit=(verification.unit or "").strip(),
        department="",
        course_code=(verification.course.code if verification.course_id else "").strip(),
        specialization=(verification.specialization or "").strip(),
    )


def _resolve_course_attendance_self_assessment(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.course_workspace.models import CourseAttendanceSelfAssessment

    try:
        assessment = CourseAttendanceSelfAssessment.objects.select_related("course").get(pk=entity_id)
    except (CourseAttendanceSelfAssessment.DoesNotExist, ValueError, TypeError):
        return _blank_scope()
    return AuditScopeSnapshot(
        branch=normalize_branch_value(assessment.branch),
        unit=(assessment.unit or "").strip(),
        department="",
        course_code=(assessment.course.code if assessment.course_id else "").strip(),
        specialization=(assessment.specialization or "").strip(),
    )


def _resolve_course_review_verification_entry(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.course_workspace.models import CourseReviewVerificationEntry

    try:
        entry = CourseReviewVerificationEntry.objects.select_related(
            "course_offering", "course_offering__course"
        ).get(pk=entity_id)
    except (CourseReviewVerificationEntry.DoesNotExist, ValueError, TypeError):
        return _blank_scope()
    course_code = ""
    if entry.course_offering_id and entry.course_offering.course_id:
        course_code = (entry.course_offering.course.code or "").strip()
    if not course_code:
        course_code = (entry.course_display_code_snapshot or "").strip()
    return AuditScopeSnapshot(
        branch=normalize_branch_value(entry.branch_snapshot),
        unit=(entry.unit_snapshot or "").strip(),
        department="",
        course_code=course_code,
        specialization=(entry.specialization_snapshot or "").strip(),
    )


def _resolve_cdp_document(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.catalog.models import Course
    from apps.cdp_builder.models import CDPDocument

    try:
        doc = CDPDocument.objects.get(pk=entity_id)
    except (CDPDocument.DoesNotExist, ValueError, TypeError):
        return _blank_scope()

    branch = normalize_branch_value(doc.branch)
    course_code = (doc.course_code or "").strip()
    unit = ""
    department = ""
    specialization = ""
    if course_code:
        course = Course.objects.filter(code=course_code, active=True).first()
        if course is not None:
            if branch:
                aligned = _course_org_fields_when_branch_aligned(course, branch)
                unit = aligned.unit
                department = aligned.department
                specialization = aligned.specialization
            else:
                course_code = course_code or (course.code or "").strip()

    return AuditScopeSnapshot(
        branch=branch,
        unit=unit,
        department=department,
        course_code=course_code,
        specialization=specialization,
    )


def _resolve_final_results_offering(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    from apps.final_results.models import FinalResultsOffering

    try:
        offering = FinalResultsOffering.objects.select_related("course").get(pk=entity_id)
    except (FinalResultsOffering.DoesNotExist, ValueError, TypeError):
        return _blank_scope()

    branch = normalize_branch_value(
        _final_results_offering_branch(offering, profile_fallback=profile_fallback)
    )
    course_scope = _scope_from_course(offering.course)
    return AuditScopeSnapshot(
        branch=branch,
        unit=course_scope.unit,
        department=course_scope.department,
        course_code=course_scope.course_code,
        specialization=course_scope.specialization,
    )


def _resolve_exam_moderation_request(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.exam_moderation.models import ExamModerationRequest

    try:
        req = ExamModerationRequest.objects.select_related("source_course").get(pk=entity_id)
    except (ExamModerationRequest.DoesNotExist, ValueError, TypeError):
        return _blank_scope()

    course_code = (req.course_code or "").strip()
    unit = (req.unit or "").strip()
    department = ""
    specialization = ""
    if req.source_course_id:
        course = req.source_course
        if not course_code:
            course_code = (course.code or "").strip()
        specialization = (course.specialization or "").strip()
        department = (course.department or "").strip()
        if not unit:
            unit = (course.unit or "").strip()

    return AuditScopeSnapshot(
        branch=normalize_branch_value(req.branch),
        unit=unit,
        department=department,
        course_code=course_code,
        specialization=specialization,
    )


def _resolve_course_audit_request(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    from apps.course_audit.models import CourseAuditRequest

    try:
        req = CourseAuditRequest.objects.select_related("course").get(pk=entity_id)
    except (CourseAuditRequest.DoesNotExist, ValueError, TypeError):
        return _blank_scope()

    course_scope = _scope_from_course(req.course)
    return AuditScopeSnapshot(
        branch=normalize_branch_value(
            _course_audit_delivery_branch(req, profile_fallback=profile_fallback)
        ),
        unit=course_scope.unit,
        department=course_scope.department,
        course_code=course_scope.course_code,
        specialization=course_scope.specialization,
    )


def _resolve_workflow_instance(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    from apps.workflows.models import WorkflowInstance

    try:
        workflow = WorkflowInstance.objects.get(pk=entity_id)
    except (WorkflowInstance.DoesNotExist, ValueError, TypeError):
        return _blank_scope()

    workflow_type = workflow.workflow_type
    if workflow_type == "CDP_APPROVAL":
        doc = workflow.cdp_documents.first()
        if doc is not None:
            return _resolve_cdp_document(doc.pk, profile_fallback=profile_fallback)
    elif workflow_type == "EXAM_MODERATION":
        req = workflow.exam_moderation_requests.first()
        if req is not None:
            return _resolve_exam_moderation_request(req.pk, profile_fallback=profile_fallback)
    elif workflow_type == "COURSE_AUDIT":
        req = getattr(workflow, "course_audit_request", None)
        if req is not None:
            return _resolve_course_audit_request(req.pk, profile_fallback=profile_fallback)
    elif workflow_type == "FINAL_RESULTS":
        offering = workflow.final_results_offerings.first()
        if offering is not None:
            return _resolve_final_results_offering(offering.pk, profile_fallback=profile_fallback)
    return _blank_scope()


def _resolve_task(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    from apps.workflows.models import Task

    try:
        task = Task.objects.select_related("workflow").get(pk=entity_id)
    except (Task.DoesNotExist, ValueError, TypeError):
        return _blank_scope()
    if task.workflow_id:
        return _resolve_workflow_instance(task.workflow_id, profile_fallback=profile_fallback)
    return _blank_scope()


def _resolve_artifact(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    from apps.artifacts.models import Artifact

    try:
        artifact = Artifact.objects.select_related("workflow").get(pk=entity_id)
    except (Artifact.DoesNotExist, ValueError, TypeError):
        return _blank_scope()
    if artifact.workflow_id:
        return _resolve_workflow_instance(artifact.workflow_id, profile_fallback=profile_fallback)
    return _blank_scope()


def _resolve_operations_task(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.academic_operations.models import OperationsTask

    try:
        task = OperationsTask.objects.get(pk=entity_id)
    except (OperationsTask.DoesNotExist, ValueError, TypeError):
        return _blank_scope()

    branch = normalize_branch_value(task.target_branch)
    unit = ""
    department = ""
    if task.scope_type == OperationsTask.SCOPE_UNIT:
        unit = (task.target_unit or "").strip()
    elif task.scope_type == OperationsTask.SCOPE_DEPARTMENT:
        department = (task.target_department or "").strip()
    return AuditScopeSnapshot(
        branch=branch,
        unit=unit,
        department=department,
    )


def _resolve_operations_task_template(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.academic_operations.models import OperationsTask, OperationsTaskTemplate

    try:
        template = OperationsTaskTemplate.objects.get(pk=entity_id)
    except (OperationsTaskTemplate.DoesNotExist, ValueError, TypeError):
        return _blank_scope()

    branch = normalize_branch_value(template.target_branch)
    unit = ""
    department = ""
    if template.scope_type == OperationsTask.SCOPE_UNIT:
        unit = (template.target_unit or "").strip()
    elif template.scope_type == OperationsTask.SCOPE_DEPARTMENT:
        department = (template.target_department or "").strip()
    return AuditScopeSnapshot(
        branch=branch,
        unit=unit,
        department=department,
    )


def _resolve_department_resource_section(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.department_resources.models import DepartmentResourceSection

    try:
        section = DepartmentResourceSection.objects.get(pk=entity_id)
    except (DepartmentResourceSection.DoesNotExist, ValueError, TypeError):
        return _blank_scope()

    return AuditScopeSnapshot(branch=normalize_branch_value(section.branch))


def _resolve_department_resource_document(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.department_resources.models import DepartmentResourceDocument

    try:
        document = DepartmentResourceDocument.objects.select_related("section").get(pk=entity_id)
    except (DepartmentResourceDocument.DoesNotExist, ValueError, TypeError):
        return _blank_scope()

    return AuditScopeSnapshot(branch=normalize_branch_value(document.section.branch))


def _resolve_certificate_request(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.certificates.models import CertificateRequest

    try:
        req = CertificateRequest.objects.get(pk=entity_id)
    except (CertificateRequest.DoesNotExist, ValueError, TypeError):
        return _blank_scope()

    return AuditScopeSnapshot(
        branch=normalize_branch_value(req.branch_snapshot),
        unit=(req.unit_snapshot or "").strip(),
        department=(req.department_snapshot or "").strip(),
    )


def _fyp_scope_snapshot(*, branch: str = "", unit: str = "", specialization: str = "") -> AuditScopeSnapshot:
    return AuditScopeSnapshot(
        branch=normalize_branch_value(branch),
        unit=(unit or "").strip(),
        specialization=(specialization or "").strip(),
    )


def _fyp_scope_from_template(template) -> AuditScopeSnapshot:
    if template is None:
        return _blank_scope()
    return _fyp_scope_snapshot(
        branch=getattr(template, "branch", "") or "",
        unit=getattr(template, "unit", "") or "",
        specialization=getattr(template, "specialization", "") or "",
    )


def _fyp_scope_from_workspace(workspace) -> AuditScopeSnapshot:
    if workspace is None:
        return _blank_scope()
    branch = (getattr(workspace, "branch", None) or "").strip()
    unit = (getattr(workspace, "unit", None) or "").strip()
    specialization = (getattr(workspace, "specialization", None) or "").strip()
    if branch:
        return _fyp_scope_snapshot(branch=branch, unit=unit, specialization=specialization)
    template = getattr(workspace, "template", None)
    if template is not None:
        return _fyp_scope_from_template(template)
    return _blank_scope()


def _fyp_scope_from_cycle(cycle) -> AuditScopeSnapshot:
    if cycle is None:
        return _blank_scope()
    return _fyp_scope_snapshot(
        branch=getattr(cycle, "branch", "") or "",
        unit=getattr(cycle, "unit", "") or "",
    )


def _fyp_get_by_pk(model, entity_id, *, select_related=()):
    try:
        qs = model.objects.all()
        if select_related:
            qs = qs.select_related(*select_related)
        return qs.get(pk=entity_id)
    except (model.DoesNotExist, ValueError, TypeError):
        return None


def _resolve_fyp_unit_cycle(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.final_year_projects.models import FYPUnitCycle

    return _fyp_scope_from_cycle(_fyp_get_by_pk(FYPUnitCycle, entity_id))


def _resolve_fyp_template(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.final_year_projects.models import FYPTemplate

    return _fyp_scope_from_template(_fyp_get_by_pk(FYPTemplate, entity_id))


def _resolve_fyp_project_workspace(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.final_year_projects.models import FYPProjectWorkspace

    return _fyp_scope_from_workspace(
        _fyp_get_by_pk(FYPProjectWorkspace, entity_id, select_related=("template",))
    )


def _resolve_fyp_previous_title(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.final_year_projects.models import FYPPreviousTitle

    row = _fyp_get_by_pk(FYPPreviousTitle, entity_id)
    if row is None:
        return _blank_scope()
    return _fyp_scope_snapshot(
        branch=row.branch,
        unit=row.unit,
        specialization=row.specialization,
    )


def _resolve_fyp_previous_title_bank_sync(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    try:
        eid = int(entity_id)
    except (TypeError, ValueError):
        return _blank_scope()
    if eid <= 0:
        return _blank_scope()
    from apps.final_year_projects.models import FYPUnitCycle, FYPTemplate

    cycle = _fyp_get_by_pk(FYPUnitCycle, eid)
    if cycle is not None:
        return _fyp_scope_from_cycle(cycle)
    template = _fyp_get_by_pk(FYPTemplate, eid)
    if template is not None:
        return _fyp_scope_from_template(template)
    return _blank_scope()


def _resolve_fyp_via_template_relation(
    entity_id,
    model,
    relation: str,
    *,
    profile_fallback: bool = True,
) -> AuditScopeSnapshot:
    del profile_fallback
    row = _fyp_get_by_pk(model, entity_id, select_related=(relation,))
    if row is None:
        return _blank_scope()
    cur = row
    for part in relation.split("__"):
        cur = getattr(cur, part, None)
        if cur is None:
            return _blank_scope()
    return _fyp_scope_from_template(cur)


def _resolve_fyp_via_path(
    entity_id,
    model,
    path: str,
    *,
    profile_fallback: bool = True,
    target: str = "workspace",
) -> AuditScopeSnapshot:
    del profile_fallback
    row = _fyp_get_by_pk(model, entity_id, select_related=(path,))
    if row is None:
        return _blank_scope()
    cur = row
    for part in path.split("__"):
        cur = getattr(cur, part, None)
        if cur is None:
            return _blank_scope()
    if target == "template":
        return _fyp_scope_from_template(cur)
    return _fyp_scope_from_workspace(cur)


def _resolve_fyp_proposal(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.final_year_projects.models import FYPProposal

    return _resolve_fyp_via_path(
        entity_id, FYPProposal, "assignment__template", target="template"
    )


def _resolve_fyp_interim_panel_member(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.final_year_projects.models import FYPInterimPresentationPanelMember

    return _resolve_fyp_via_path(
        entity_id, FYPInterimPresentationPanelMember, "panel__template", target="template"
    )


def _resolve_fyp_final_panel_member(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.final_year_projects.models import FYPFinalPresentationPanelMember

    return _resolve_fyp_via_path(
        entity_id, FYPFinalPresentationPanelMember, "panel__template", target="template"
    )


def _resolve_fyp_interim_panel_submission(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.final_year_projects.models import FYPInterimPresentationPanelSubmission

    return _resolve_fyp_via_path(
        entity_id,
        FYPInterimPresentationPanelSubmission,
        "assignment__workspace",
        target="workspace",
    )


def _resolve_fyp_final_panel_submission(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.final_year_projects.models import FYPFinalPresentationPanelSubmission

    return _resolve_fyp_via_path(
        entity_id,
        FYPFinalPresentationPanelSubmission,
        "assignment__workspace",
        target="workspace",
    )


def _resolve_fyp_report_review_chapter_criterion(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.final_year_projects.models import FYPReportReviewChapterCriterion

    return _resolve_fyp_via_path(
        entity_id,
        FYPReportReviewChapterCriterion,
        "criteria_set__template",
        target="template",
    )


def _resolve_fyp_report_review_ai_result(entity_id, *, profile_fallback: bool = True) -> AuditScopeSnapshot:
    del profile_fallback
    from apps.final_year_projects.models import FYPProjectReportReviewAIResult

    return _resolve_fyp_via_path(
        entity_id,
        FYPProjectReportReviewAIResult,
        "report_review__workspace",
        target="workspace",
    )


def _build_fyp_audit_scope_resolvers() -> dict:
    from apps.final_year_projects import models as fyp_models

    return {
        "FYPUnitCycle": _resolve_fyp_unit_cycle,
        "FYPTemplate": _resolve_fyp_template,
        "FYPProjectWorkspace": _resolve_fyp_project_workspace,
        "FYPPreviousTitle": _resolve_fyp_previous_title,
        "FYPPreviousTitleBankSync": _resolve_fyp_previous_title_bank_sync,
        "FYPSupervisorAssignment": lambda eid, **kw: _resolve_fyp_via_template_relation(
            eid, fyp_models.FYPSupervisorAssignment, "template", **kw
        ),
        "FYPProposal": _resolve_fyp_proposal,
        "FYPPanelReview": lambda eid, **kw: _resolve_fyp_via_path(
            eid, fyp_models.FYPPanelReview, "proposal__assignment__template", target="template", **kw
        ),
        "FYPProposalAIReview": lambda eid, **kw: _resolve_fyp_via_path(
            eid, fyp_models.FYPProposalAIReview, "proposal__assignment__template", target="template", **kw
        ),
        "FYPProposalCoordinatorReview": lambda eid, **kw: _resolve_fyp_via_path(
            eid,
            fyp_models.FYPProposalCoordinatorReview,
            "proposal__assignment__template",
            target="template",
            **kw,
        ),
        "FYPProposalStudent": lambda eid, **kw: _resolve_fyp_via_path(
            eid, fyp_models.FYPProposalStudent, "proposal__assignment__template", target="template", **kw
        ),
        "FYPAssessmentTaskPlan": lambda eid, **kw: _resolve_fyp_via_template_relation(
            eid, fyp_models.FYPAssessmentTaskPlan, "template", **kw
        ),
        "FYPCorrectionRequest": lambda eid, **kw: _resolve_fyp_via_template_relation(
            eid, fyp_models.FYPCorrectionRequest, "template", **kw
        ),
        "FYPInterimPresentationPanel": lambda eid, **kw: _resolve_fyp_via_template_relation(
            eid, fyp_models.FYPInterimPresentationPanel, "template", **kw
        ),
        "FYPInterimPresentationPanelMember": _resolve_fyp_interim_panel_member,
        "FYPInterimPresentationAssignment": lambda eid, **kw: _resolve_fyp_via_path(
            eid, fyp_models.FYPInterimPresentationAssignment, "workspace", target="workspace", **kw
        ),
        "FYPInterimPresentationPanelSubmission": _resolve_fyp_interim_panel_submission,
        "FYPFinalPresentationPanel": lambda eid, **kw: _resolve_fyp_via_template_relation(
            eid, fyp_models.FYPFinalPresentationPanel, "template", **kw
        ),
        "FYPFinalPresentationPanelMember": _resolve_fyp_final_panel_member,
        "FYPFinalPresentationAssignment": lambda eid, **kw: _resolve_fyp_via_path(
            eid, fyp_models.FYPFinalPresentationAssignment, "workspace", target="workspace", **kw
        ),
        "FYPFinalPresentationExternalPanelMember": lambda eid, **kw: _resolve_fyp_via_path(
            eid,
            fyp_models.FYPFinalPresentationExternalPanelMember,
            "assignment__workspace",
            target="workspace",
            **kw,
        ),
        "FYPFinalPresentationPanelSubmission": _resolve_fyp_final_panel_submission,
        "FYPReportReviewCriteriaSet": lambda eid, **kw: _resolve_fyp_via_template_relation(
            eid, fyp_models.FYPReportReviewCriteriaSet, "template", **kw
        ),
        "FYPReportReviewChapterCriterion": _resolve_fyp_report_review_chapter_criterion,
        "FYPProjectReportReview": lambda eid, **kw: _resolve_fyp_via_path(
            eid, fyp_models.FYPProjectReportReview, "workspace", target="workspace", **kw
        ),
        "FYPProjectReportReviewAIResult": _resolve_fyp_report_review_ai_result,
        "FYPProjectSupervisorAssessment": lambda eid, **kw: _resolve_fyp_via_path(
            eid, fyp_models.FYPProjectSupervisorAssessment, "workspace", target="workspace", **kw
        ),
        "FYPProjectLogbookEntry": lambda eid, **kw: _resolve_fyp_via_path(
            eid, fyp_models.FYPProjectLogbookEntry, "workspace", target="workspace", **kw
        ),
        "FYPProjectLogbookAssessment": lambda eid, **kw: _resolve_fyp_via_path(
            eid, fyp_models.FYPProjectLogbookAssessment, "workspace", target="workspace", **kw
        ),
        "FYPProjectFinalAssessmentRecord": lambda eid, **kw: _resolve_fyp_via_path(
            eid, fyp_models.FYPProjectFinalAssessmentRecord, "workspace", target="workspace", **kw
        ),
        "FYPProjectInterimPresentationAssessment": lambda eid, **kw: _resolve_fyp_via_path(
            eid,
            fyp_models.FYPProjectInterimPresentationAssessment,
            "workspace",
            target="workspace",
            **kw,
        ),
        "FYPProjectFinalPresentationAssessment": lambda eid, **kw: _resolve_fyp_via_path(
            eid,
            fyp_models.FYPProjectFinalPresentationAssessment,
            "workspace",
            target="workspace",
            **kw,
        ),
    }


_FYP_AUDIT_SCOPE_RESOLVERS = _build_fyp_audit_scope_resolvers()


def branch_from_audit_json_payload(before: Any = None, after: Any = None) -> str:
    """Recognized branch string from audit JSON payloads (backfill fallback only)."""
    for payload in (after, before):
        if not isinstance(payload, dict):
            continue
        raw = payload.get("branch")
        if raw in (None, ""):
            raw = payload.get("target_branch")
        if raw in (None, ""):
            continue
        normalized = normalize_branch_value(raw)
        if branch_from_config_value(normalized):
            return normalized
    return ""


def resolve_audit_scope(
    entity_type: str,
    entity_id,
    *,
    before: Any = None,
    after: Any = None,
    profile_fallback: bool = True,
) -> AuditScopeSnapshot:
    """Resolve denormalized audit scope for supported entity types."""
    entity_type = (entity_type or "").strip()
    if not entity_type or entity_id in (None, ""):
        return _blank_scope()

    resolvers = {
        "CDPDocument": _resolve_cdp_document,
        "FinalResultsOffering": _resolve_final_results_offering,
        "ExamModerationRequest": _resolve_exam_moderation_request,
        "CourseAuditRequest": _resolve_course_audit_request,
        "CourseOffering": _resolve_course_offering,
        "CourseStaffAssignment": _resolve_course_staff_assignment,
        "CourseTermArchiveRequest": _resolve_course_term_archive_request,
        "StaffSemesterTimetable": _resolve_staff_semester_timetable,
        "CourseFileAudit": _resolve_course_file_audit,
        "CourseElearningVerification": _resolve_course_elearning_verification,
        "CourseAttendanceSelfAssessment": _resolve_course_attendance_self_assessment,
        "CourseReviewVerificationEntry": _resolve_course_review_verification_entry,
        "WorkflowInstance": _resolve_workflow_instance,
        "Task": _resolve_task,
        "Artifact": _resolve_artifact,
        "OperationsTask": _resolve_operations_task,
        "OperationsTaskTemplate": _resolve_operations_task_template,
        "DepartmentResourceSection": _resolve_department_resource_section,
        "DepartmentResourceDocument": _resolve_department_resource_document,
        "CertificateRequest": _resolve_certificate_request,
    }
    resolver = resolvers.get(entity_type)
    if resolver is None:
        resolver = _FYP_AUDIT_SCOPE_RESOLVERS.get(entity_type)
    if resolver is None:
        scope = _blank_scope()
    else:
        try:
            scope = resolver(entity_id, profile_fallback=profile_fallback)
        except Exception:
            scope = _blank_scope()

    if not profile_fallback and not scope.branch:
        json_branch = branch_from_audit_json_payload(before, after)
        if json_branch:
            return AuditScopeSnapshot(
                branch=json_branch,
                unit=scope.unit,
                department=scope.department,
                course_code=scope.course_code,
                specialization=scope.specialization,
            )
    return scope


def create_audit_log(
    actor,
    action: str,
    entity_type: str,
    entity_id,
    *,
    before: Any = None,
    after: Any = None,
    scope: AuditScopeSnapshot | None = None,
) -> AuditLog:
    if scope is None:
        scope = resolve_audit_scope(entity_type, entity_id, before=before, after=after)
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        before=before,
        after=after,
        scope_branch=scope.branch,
        scope_unit=scope.unit,
        scope_department=scope.department,
        scope_course_code=scope.course_code,
        scope_specialization=scope.specialization,
    )
