"""
Audit dashboard scope: which audit logs (and artifacts) a user can see.

Populated ``scope_branch`` rows (BS-2A/BS-2B): ``user_may_view_scoped_audit_log`` enforces
branch match first, then role responsibility (HoU unit, HoD department, PC specialization/course,
ADMIN branch-only).

Blank-scope legacy rows: live delivery-branch resolution when safe, then branch-aware course-code
matching or per-``entity_type`` helpers (certificates, advising, FYP, Ejada, invigilation, etc.).

Superuser: unfiltered list (same queryset cap).
"""
from django.conf import settings
from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.models import StaffProfile
from apps.accounts.role_policy import has_staff_profile, user_may_view_audit_dashboard
from apps.accounts.role_resolution import get_effective_role_key
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.leadership_course_scope import (
    get_courses_for_branch,
    get_courses_for_department,
    get_courses_for_specialization,
    get_courses_for_unit,
    leadership_department_label_matches,
    leadership_unit_label_matches,
)
from apps.catalog.models import Course
from apps.workflows.audit_log import AuditScopeSnapshot, resolve_audit_scope
from apps.workflows.models import AuditLog


def _fyp_audit_extended() -> bool:
    """FYP audit rows beyond template create/update (supervisor assignment, proposals, etc.)."""
    return getattr(settings, "FYP_ENABLE_ADVANCED_WORKFLOW", False) or getattr(
        settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False
    )


_PHASE3_FYP_PROPOSAL_AUDIT_ACTIONS = frozenset(
    {
        "FYP_PROPOSALS_SENT_TO_PANEL",
        "FYP_PANEL_REJECTED",
        "FYP_PANEL_MODIFICATIONS_REQUESTED",
        "FYP_PANEL_APPROVED",
        "FYP_PROPOSAL_REVISION_SUBMITTED",
    }
)


def _fyp_proposal_review_path_active() -> bool:
    if not getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False):
        return False
    return (
        getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False)
        or getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False)
        or getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False)
    )


def _fyp_phase3_flags_active() -> bool:
    return _fyp_proposal_review_path_active() and getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False)


def _fyp_ai_coordinator_flags_active() -> bool:
    return _fyp_proposal_review_path_active() and (
        getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False)
        or getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False)
    )


def _fyp_hou_flags_active() -> bool:
    return _fyp_proposal_review_path_active() and getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False)


def _fyp_phase4_flags_active() -> bool:
    return _fyp_hou_flags_active() and getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False)


_PHASE4_FYP_PROPOSAL_AUDIT_ACTIONS = frozenset(
    {
        "FYP_PROPOSAL_SELECTED_FOR_HOU",
        "FYP_PROPOSAL_UNSELECTED_FOR_HOU",
        "FYP_HOU_PACKAGE_SELECTION_CORRECTED",
        "FYP_HOU_PROPOSAL_APPROVED",
        "FYP_HOU_PROPOSAL_RETURNED",
        "FYP_HOU_RETURN_ROUTED_TO_LPC",
        "FYP_HOU_RETURN_ROUTED_TO_SUPERVISOR_REPLACEMENT",
    }
)

_PHASE4_FYP_CORRECTION_AUDIT_ACTIONS = frozenset(
    {
        "FYP_APPROVED_PROPOSAL_CORRECTED",
        "FYP_STUDENT_ASSIGNMENT_CORRECTED",
    }
)

_C5B_FYP_AI_COORDINATOR_AUDIT_ACTIONS = frozenset(
    {
        "FYP_AI_PROPOSAL_REVIEW_REQUESTED",
        "FYP_AI_PROPOSAL_REVIEW_COMPLETED",
        "FYP_AI_PROPOSAL_REVIEW_FAILED",
        "FYP_AI_PROPOSAL_REVIEW_STALE",
        "FYP_COORDINATOR_PROPOSAL_APPROVED",
        "FYP_COORDINATOR_PROPOSAL_APPROVED_WITH_MODIFICATIONS",
        "FYP_COORDINATOR_PROPOSAL_MODIFICATIONS_REQUESTED",
        "FYP_COORDINATOR_PROPOSAL_RETURNED",
        "FYP_COORDINATOR_PROPOSAL_REJECTED",
        "FYP_COORDINATOR_PROPOSAL_DECISION_CORRECTED",
        "FYP_PROPOSAL_SLOT_REOPENED",
    }
)

_FYP_UNIT_CYCLE_AUDIT_ACTIONS = frozenset(
    {
        "FYP_UNIT_CYCLE_CREATED",
        "FYP_UNIT_CYCLE_ARCHIVED",
        "FYP_UNIT_CYCLE_DELETED",
    }
)

_FYP_CORRECTION_REQUEST_AUDIT_ACTIONS = frozenset(
    {
        "FYP_CORRECTION_REQUESTED",
        "FYP_CORRECTION_RETURNED",
        "FYP_CORRECTION_LEVEL_RECOMMENDED",
        "FYP_CORRECTION_LEVEL_NOT_RECOMMENDED",
        "FYP_CORRECTION_LPC_APPROVED_APPLIED",
        "FYP_CORRECTION_LPC_REJECTED",
        "FYP_CORRECTION_PC_APPROVED_APPLIED",
        "FYP_CORRECTION_PC_REJECTED",
        "FYP_CORRECTION_UPC_APPROVED_APPLIED",
        "FYP_CORRECTION_CANCELLED",
    }
)


def _fyp_phase4_proposal_scoped_visible(user, prop, log) -> bool:
    from apps.final_year_projects import permissions as fyp_perm
    from apps.final_year_projects.models import FYPTemplate, FYPTemplateProjectCoordinator

    if getattr(log, "actor_id", None) == user.id:
        return True
    template = prop.assignment.template
    if not fyp_perm.user_may_view_template(user, template):
        return False
    if prop.assignment.supervisor_id == user.id:
        return True
    if fyp_perm.user_is_program_coordinator_for_template(user, template):
        return True
    if fyp_perm.user_is_upc_for_template(user, template):
        return True
    if template.created_by_id == user.id:
        return True
    if FYPTemplateProjectCoordinator.objects.filter(
        template=template, user=user, level=prop.assignment.level
    ).exists():
        return True
    if fyp_perm.user_is_hou_for_template(user, template) and template.hou_package_state in (
        FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU,
        FYPTemplate.HOU_PACKAGE_RETURNED,
        FYPTemplate.HOU_PACKAGE_APPROVED,
    ):
        return True
    return False


def _fyp_proposal_student_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "FYPProposalStudent":
        return False
    action = (getattr(log, "action", None) or "").strip()
    if not _fyp_phase4_flags_active():
        if action not in _PHASE4_FYP_CORRECTION_AUDIT_ACTIONS or not _fyp_hou_flags_active():
            return False
    from apps.final_year_projects.models import FYPProposalStudent

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    row = FYPProposalStudent.objects.select_related("proposal__assignment__template").filter(pk=eid).first()
    if not row:
        return False
    return _fyp_phase4_proposal_scoped_visible(user, row.proposal, log)


def _fyp_phase3_proposal_scoped_visible(user, prop, log) -> bool:
    from apps.final_year_projects import permissions as fyp_perm
    from apps.final_year_projects.models import FYPPanelReview, FYPTemplateProjectCoordinator

    if getattr(log, "actor_id", None) == user.id:
        return True
    template = prop.assignment.template
    if not fyp_perm.user_may_view_template(user, template):
        return False
    if prop.assignment.supervisor_id == user.id:
        return True
    if fyp_perm.user_is_program_coordinator_for_template(user, template):
        return True
    if fyp_perm.user_is_upc_for_template(user, template):
        return True
    if template.created_by_id == user.id:
        return True
    if FYPTemplateProjectCoordinator.objects.filter(
        template=template, user=user, level=prop.assignment.level
    ).exists():
        return True
    if fyp_perm.user_is_panel_member_for_level(user, template, prop.assignment.level):
        return True
    return False


def _fyp_fyppanelreview_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "FYPPanelReview":
        return False
    if not _fyp_phase3_flags_active():
        return False
    from apps.final_year_projects.models import FYPPanelReview

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    rev = FYPPanelReview.objects.select_related("proposal__assignment__template").filter(pk=eid).first()
    if not rev:
        return False
    return _fyp_phase3_proposal_scoped_visible(user, rev.proposal, log)


def _normalize_unit(value: str) -> str:
    """
    Normalize unit strings so slight wording / punctuation differences still match.
    Example: "Electrical & Electronics Engineering" vs
             "Electrical, Electronics & Computer Engineering."
    """
    if not value:
        return ""
    v = value.lower()
    for ch in [",", ".", "&"]:
        v = v.replace(ch, " ")
    # Remove generic words that differ across labels
    for token in ["engineering", "unit", "department"]:
        v = v.replace(token, " ")
    # Collapse whitespace
    v = " ".join(v.split())
    return v


def _normalize_specialization(value: str) -> str:
    """
    Normalize specialization strings (e.g. 'Computer Engineering', 'Computer Eng.')
    so minor punctuation / spacing differences still match.
    """
    if not value:
        return ""
    v = value.lower()
    for ch in [",", ".", "&", "/"]:
        v = v.replace(ch, " ")
    v = " ".join(v.split())
    return v


def get_allowed_course_codes_for_user(user):
    """
    Return set of course codes the user is allowed to see in audit/artifacts.
    Superuser: all codes from Course (active).
    Non-superusers: require StaffProfile (no UserRole-only broad access); then HoU by unit+branch,
    HoD by department+branch (via ``apps.catalog.leadership_course_scope``), PC by specialization+branch,
    ADMIN by profile branch only (not cross-branch).
    """
    if user.is_superuser:
        return set(Course.objects.filter(active=True).values_list("code", flat=True))

    # Scoping requires org metadata; UserRole-only users without StaffProfile get no course scope.
    if not has_staff_profile(user):
        return set()

    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return set()

    role_key = get_effective_role_key(user)
    if not role_key:
        return set()

    unit = (profile.unit or "").strip()
    specialization = (profile.specialization or "").strip()
    branch = (profile.branch or "").strip() or UtasBranch.MUSCAT

    if role_key == "HOU":
        if not unit:
            return set()
        return set(get_courses_for_unit(unit, branch=branch).values_list("code", flat=True))

    if role_key == "HOD":
        department = (profile.department or "").strip()
        if not department:
            return set()
        return set(get_courses_for_department(department, branch=branch).values_list("code", flat=True))

    # Program Coordinators: specialization (+ branch); if blank specialization, unit (+ branch).
    if role_key == "PROGRAM_COORDINATOR":
        if specialization:
            return set(
                get_courses_for_specialization(specialization, branch=branch).values_list(
                    "code", flat=True
                )
            )
        if not unit:
            return set()
        return set(get_courses_for_unit(unit, branch=branch).values_list("code", flat=True))

    # Admin role: branch-scoped active courses only (not institution-wide).
    if role_key == "ADMIN":
        if not (profile.branch or "").strip():
            return set()
        return set(get_courses_for_branch(branch).values_list("code", flat=True))

    return set()


def user_may_view_scoped_audit_log(user, log, *, scope: AuditScopeSnapshot | None = None) -> bool:
    """
    True when a populated-scope AuditLog row is visible under branch isolation (BS-2B).

    Superuser: always True. Non-superusers without StaffProfile: False.
    Branch must match first; role responsibility (unit/department/specialization/course) applies next.
    """
    if user.is_superuser:
        return True

    if scope is None:
        scope_branch = normalize_branch_value(getattr(log, "scope_branch", None) or "")
        if not scope_branch:
            return False
        scope = AuditScopeSnapshot(
            branch=scope_branch,
            unit=(getattr(log, "scope_unit", None) or "").strip(),
            department=(getattr(log, "scope_department", None) or "").strip(),
            course_code=(getattr(log, "scope_course_code", None) or "").strip(),
            specialization=(getattr(log, "scope_specialization", None) or "").strip(),
        )

    if not scope.branch:
        return False

    if not has_staff_profile(user):
        return False

    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return False

    profile_branch = normalize_branch_value(profile.branch)
    if not profile_branch:
        return False
    if not branches_equivalent(profile_branch, scope.branch):
        return False

    # Academic operations: after branch match, reuse task/template visibility (BS-3B).
    if log is not None:
        entity_type = (getattr(log, "entity_type", None) or "").strip()
        if entity_type == "OperationsTask" and _academic_operations_task_audit_visible(
            user, log
        ):
            return True
        if entity_type == "OperationsTaskTemplate" and (
            _academic_operations_template_audit_visible(user, log)
        ):
            return True
        if entity_type == "DepartmentResourceSection":
            return _department_resources_section_audit_visible(user, log)
        if entity_type == "DepartmentResourceDocument":
            return _department_resources_document_audit_visible(user, log)
        if entity_type == "CertificateRequest":
            return _certificate_request_audit_visible(user, log)
        if entity_type.startswith("FYP"):
            # Populated-scope FYP rows are decided by FYP entity helpers after the
            # BS-2 branch match; do not fall through to generic PC/HoU role matching
            # (which would leak advanced-disabled proposal rows on specialization match).
            return _fyp_populated_scope_audit_visible(user, log)

    role_key = get_effective_role_key(user)
    if not role_key:
        return False

    if role_key == "ADMIN":
        return True

    if role_key == "HOU":
        profile_unit = (profile.unit or "").strip()
        if not profile_unit:
            return False
        if scope.unit:
            return leadership_unit_label_matches(profile_unit, scope.unit)
        if scope.course_code:
            return scope.course_code in get_allowed_course_codes_for_user(user)
        return False

    if role_key == "HOD":
        profile_department = (profile.department or "").strip()
        if not profile_department:
            return False
        if scope.department:
            return leadership_department_label_matches(profile_department, scope.department)
        if scope.course_code:
            return scope.course_code in get_allowed_course_codes_for_user(user)
        return False

    if role_key == "PROGRAM_COORDINATOR":
        if scope.course_code:
            return scope.course_code in get_allowed_course_codes_for_user(user)
        profile_spec = (profile.specialization or "").strip()
        if scope.specialization and profile_spec:
            target = _normalize_specialization(profile_spec)
            spec_norm = _normalize_specialization(scope.specialization)
            if target and spec_norm:
                return (
                    spec_norm == target
                    or target in spec_norm
                    or spec_norm in target
                )
        profile_unit = (profile.unit or "").strip()
        if not profile_spec and profile_unit and scope.unit:
            return leadership_unit_label_matches(profile_unit, scope.unit)
        return False

    return False


def resolve_entity_to_course_code(entity_type, entity_id):
    """
    Resolve (entity_type, entity_id) to a course_code if the entity is tied to a course.
    Returns None if not resolvable or not course-scoped.
    """
    if not entity_type or not entity_id:
        return None
    try:
        eid = int(entity_id)
    except (TypeError, ValueError):
        return None

    if entity_type == "CDPDocument":
        from apps.cdp_builder.models import CDPDocument
        try:
            doc = CDPDocument.objects.values_list("course_code", flat=True).get(pk=eid)
            return doc
        except CDPDocument.DoesNotExist:
            return None

    if entity_type == "WorkflowInstance":
        from apps.workflows.models import WorkflowInstance
        try:
            wf = WorkflowInstance.objects.get(pk=eid)
        except WorkflowInstance.DoesNotExist:
            return None
        doc = wf.cdp_documents.select_related().first()
        if doc:
            return doc.course_code
        return (wf.context or {}).get("course_code")

    if entity_type == "Task":
        from apps.workflows.models import Task
        try:
            task = Task.objects.select_related("workflow").get(pk=eid)
        except Task.DoesNotExist:
            return None
        wf = task.workflow
        doc = wf.cdp_documents.first()
        if doc:
            return doc.course_code
        return (wf.context or {}).get("course_code")

    if entity_type == "Artifact":
        from apps.artifacts.models import Artifact
        try:
            art = Artifact.objects.select_related("workflow").get(pk=eid)
        except Artifact.DoesNotExist:
            return None
        if not art.workflow_id:
            return None
        wf = art.workflow
        doc = wf.cdp_documents.first()
        if doc:
            return doc.course_code
        return (wf.context or {}).get("course_code")

    if entity_type == "ExamModerationRequest":
        from apps.exam_moderation.models import ExamModerationRequest
        try:
            req = ExamModerationRequest.objects.values_list("course_code", flat=True).get(pk=eid)
            return req
        except ExamModerationRequest.DoesNotExist:
            return None

    if entity_type == "CourseAuditRequest":
        from apps.course_audit.models import CourseAuditRequest
        try:
            return (
                CourseAuditRequest.objects.select_related("course")
                .values_list("course__code", flat=True)
                .get(pk=eid)
            )
        except CourseAuditRequest.DoesNotExist:
            return None

    if entity_type == "FinalResultsOffering":
        from apps.final_results.models import FinalResultsOffering
        try:
            return (
                FinalResultsOffering.objects.select_related("course")
                .values_list("course__code", flat=True)
                .get(pk=eid)
            )
        except FinalResultsOffering.DoesNotExist:
            return None

    if entity_type == "FinalResultsLabEntryRequest":
        from apps.final_results.models import FinalResultsLabEntryRequest
        try:
            return (
                FinalResultsLabEntryRequest.objects.select_related("offering__course")
                .values_list("offering__course__code", flat=True)
                .get(pk=eid)
            )
        except FinalResultsLabEntryRequest.DoesNotExist:
            return None

    return None


def _certificate_request_audit_visible(user, log) -> bool:
    """True if this AuditLog row is a certificate request the user may view (org-scoped)."""
    if getattr(log, "entity_type", None) != "CertificateRequest":
        return False
    from apps.certificates.models import CertificateRequest
    from apps.certificates.policy import user_can_view_certificate_request

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    try:
        req = CertificateRequest.objects.get(pk=eid)
    except CertificateRequest.DoesNotExist:
        return False
    return user_can_view_certificate_request(user, req)


def _advisory_audit_run_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "AdvisoryAuditRun":
        return False
    from apps.accounts.role_policy import user_may_run_advisory_audit
    from apps.accounts.staff_org import resolve_unit_for_org_chart
    from apps.advising.models import AdvisoryAuditRun

    if not user_may_run_advisory_audit(user):
        return False
    if user.is_superuser:
        return True
    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    run = AdvisoryAuditRun.objects.filter(pk=eid).only("created_by_id", "scope_unit").first()
    if not run:
        return False
    if getattr(log, "actor_id", None) == user.id or run.created_by_id == user.id:
        return True
    try:
        profile = user.staff_profile
    except Exception:
        return False
    unit = resolve_unit_for_org_chart((profile.unit or "").strip())
    return bool(unit and run.scope_unit and unit == run.scope_unit)


def _advising_action_audit_visible(user, log) -> bool:
    """
    True if this AuditLog row is an advising action with at least one linked catalog course
    in the viewer's allowed course scope (PC/HoU/HoD/ADMIN-style scope from StaffProfile).
    """
    if getattr(log, "entity_type", None) != "AdvisingAction":
        return False
    from apps.advising.models import AdvisingAction

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    try:
        action = AdvisingAction.objects.prefetch_related("linked_courses__course").get(pk=eid)
    except AdvisingAction.DoesNotExist:
        return False
    codes_on_action = set(action.linked_courses.values_list("course__code", flat=True))
    if not codes_on_action:
        return False
    allowed = get_allowed_course_codes_for_user(user)
    return bool(codes_on_action & allowed)


def _department_resources_section_audit_visible(user, log) -> bool:
    """Section audit rows: same-branch resource managers only (BS-4C)."""
    if getattr(log, "entity_type", None) != "DepartmentResourceSection":
        return False
    from apps.accounts.role_policy import can_manage_department_resources
    from apps.department_resources import services as dept_svc
    from apps.department_resources.models import DepartmentResourceSection

    if not can_manage_department_resources(user):
        return False
    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    section = DepartmentResourceSection.objects.filter(pk=eid).first()
    if not section:
        return False
    return dept_svc.user_can_manage_section(user, section)


def _department_resources_document_audit_visible(user, log) -> bool:
    """Document audit rows: same-branch resource managers only (BS-4C)."""
    if getattr(log, "entity_type", None) != "DepartmentResourceDocument":
        return False
    from apps.accounts.role_policy import can_manage_department_resources
    from apps.department_resources import services as dept_svc
    from apps.department_resources.models import DepartmentResourceDocument

    if not can_manage_department_resources(user):
        return False
    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    document = (
        DepartmentResourceDocument.objects.select_related("section").filter(pk=eid).first()
    )
    if not document:
        return False
    return dept_svc.user_can_manage_document(user, document)


def _department_resources_audit_visible(user, log) -> bool:
    """
    Department Resources central audit rows (legacy blank scope_branch fallback).
    """
    et = getattr(log, "entity_type", None)
    if et == "DepartmentResourceSection":
        return _department_resources_section_audit_visible(user, log)
    if et == "DepartmentResourceDocument":
        return _department_resources_document_audit_visible(user, log)
    return False


def _academic_operations_task_audit_visible(user, log) -> bool:
    """
    Academic operations task rows: coordinators who manage the task, or any staff
    who can see the task on the board/detail (same visibility rules as list_visible).
    """
    if getattr(log, "entity_type", None) != "OperationsTask":
        return False
    from apps.accounts.role_policy import user_may_manage_academic_operations
    from apps.academic_operations import services as acad_svc
    from apps.academic_operations.models import OperationsTask

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    try:
        task = OperationsTask.objects.get(pk=eid)
    except OperationsTask.DoesNotExist:
        return False
    if user_may_manage_academic_operations(user) and acad_svc.user_can_manage_task(
        user, task
    ):
        return True
    return acad_svc.user_can_view_task(user, task)


def _academic_operations_template_audit_visible(user, log) -> bool:
    """Template-level audit: only academic operations managers for that template."""
    if getattr(log, "entity_type", None) != "OperationsTaskTemplate":
        return False
    from apps.accounts.role_policy import user_may_manage_academic_operations
    from apps.academic_operations import services as acad_svc
    from apps.academic_operations.models import OperationsTaskTemplate

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    try:
        tmpl = OperationsTaskTemplate.objects.get(pk=eid)
    except OperationsTaskTemplate.DoesNotExist:
        return False
    return user_may_manage_academic_operations(user) and acad_svc.user_can_manage_template(
        user, tmpl
    )


def _fyp_correction_request_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "FYPCorrectionRequest":
        return False
    action = (getattr(log, "action", None) or "").strip()
    if action not in _FYP_CORRECTION_REQUEST_AUDIT_ACTIONS:
        return False
    if not _fyp_phase4_flags_active():
        return False
    from apps.final_year_projects.models import FYPCorrectionRequest, FYPTemplate
    from apps.final_year_projects import permissions as fyp_perm

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    req = FYPCorrectionRequest.objects.select_related("template", "proposal").filter(pk=eid).first()
    if not req:
        return False
    if getattr(log, "actor_id", None) == user.id:
        return True
    if not fyp_perm.user_may_view_template(user, req.template):
        return False
    if fyp_perm.user_is_program_coordinator_for_template(user, req.template):
        return True
    if fyp_perm.user_is_upc_for_template(user, req.template):
        return True
    if req.proposal_id and req.proposal.assignment.supervisor_id == user.id:
        return True
    from apps.final_year_projects.models import FYPTemplateProjectCoordinator

    if FYPTemplateProjectCoordinator.objects.filter(
        template=req.template, user=user, level=req.level
    ).exists():
        return True
    if fyp_perm.user_is_hou_for_template(user, req.template) and req.template.hou_package_state in (
        FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU,
        FYPTemplate.HOU_PACKAGE_RETURNED,
        FYPTemplate.HOU_PACKAGE_APPROVED,
    ):
        return True
    return False


def _fyp_unit_cycle_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "FYPUnitCycle":
        return False
    action = (getattr(log, "action", None) or "").strip()
    if action not in _FYP_UNIT_CYCLE_AUDIT_ACTIONS:
        return False
    from apps.final_year_projects.models import FYPUnitCycle
    from apps.final_year_projects import permissions as fyp_perm

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    if action == "FYP_UNIT_CYCLE_DELETED":
        return getattr(log, "actor_id", None) == user.id or user.is_superuser
    cycle = FYPUnitCycle.objects.filter(pk=eid).first()
    if not cycle:
        return getattr(log, "actor_id", None) == user.id
    if getattr(log, "actor_id", None) == user.id:
        return True
    return fyp_perm.user_may_view_unit_cycle(user, cycle)


def _fyp_template_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "FYPTemplate":
        return False
    from apps.final_year_projects.models import FYPTemplate
    from apps.final_year_projects import permissions as fyp_perm

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    tpl = FYPTemplate.objects.filter(pk=eid).first()
    if not tpl:
        return False
    return fyp_perm.user_may_view_template(user, tpl)


def _fyp_project_workspace_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "FYPProjectWorkspace":
        return False
    from apps.final_year_projects.models import FYPProjectWorkspace
    from apps.final_year_projects import permissions as fyp_perm

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    workspace = FYPProjectWorkspace.objects.select_related("template").filter(pk=eid).first()
    if not workspace:
        return getattr(log, "actor_id", None) == user.id
    return fyp_perm.user_may_view_project_workspace(user, workspace)


def _fyp_populated_scope_audit_visible(user, log) -> bool:
    """Populated scope_branch FYP rows: reuse entity helpers after BS-2 branch match."""
    if _fyp_unit_cycle_audit_visible(user, log):
        return True
    if _fyp_template_audit_visible(user, log):
        return True
    if _fyp_project_workspace_audit_visible(user, log):
        return True
    if _fyp_fyppanelreview_audit_visible(user, log):
        return True
    if _fyp_proposal_student_audit_visible(user, log):
        return True
    if _fyp_correction_request_audit_visible(user, log):
        return True
    if _fyp_proposal_audit_visible(user, log):
        return True
    if _fyp_ai_review_audit_visible(user, log):
        return True
    if _fyp_coordinator_review_audit_visible(user, log):
        return True
    if _fyp_supervisor_assignment_audit_visible(user, log):
        return True
    return False


def _fyp_proposal_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "FYPProposal":
        return False
    from apps.final_year_projects.models import FYPProposal
    from apps.final_year_projects import permissions as fyp_perm

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    prop = FYPProposal.objects.select_related("assignment__template").filter(pk=eid).first()
    if not prop:
        return False
    action = (getattr(log, "action", None) or "").strip()
    advanced = getattr(settings, "FYP_ENABLE_ADVANCED_WORKFLOW", False)
    if action in _PHASE3_FYP_PROPOSAL_AUDIT_ACTIONS and _fyp_phase3_flags_active():
        return _fyp_phase3_proposal_scoped_visible(user, prop, log)
    if action in _PHASE4_FYP_PROPOSAL_AUDIT_ACTIONS and _fyp_hou_flags_active():
        return _fyp_phase4_proposal_scoped_visible(user, prop, log)
    if action in _C5B_FYP_AI_COORDINATOR_AUDIT_ACTIONS and _fyp_ai_coordinator_flags_active():
        return _fyp_phase4_proposal_scoped_visible(user, prop, log)
    if advanced:
        return fyp_perm.user_may_view_template(user, prop.assignment.template)
    return False


def _fyp_ai_review_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "FYPProposalAIReview":
        return False
    action = (getattr(log, "action", None) or "").strip()
    if action not in _C5B_FYP_AI_COORDINATOR_AUDIT_ACTIONS or not _fyp_ai_coordinator_flags_active():
        return False
    from apps.final_year_projects.models import FYPProposalAIReview

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    review = FYPProposalAIReview.objects.select_related("proposal__assignment__template").filter(pk=eid).first()
    if not review:
        return False
    return _fyp_phase4_proposal_scoped_visible(user, review.proposal, log)


def _fyp_coordinator_review_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "FYPProposalCoordinatorReview":
        return False
    action = (getattr(log, "action", None) or "").strip()
    if action not in _C5B_FYP_AI_COORDINATOR_AUDIT_ACTIONS or not _fyp_ai_coordinator_flags_active():
        return False
    from apps.final_year_projects.models import FYPProposalCoordinatorReview

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    row = FYPProposalCoordinatorReview.objects.select_related("proposal__assignment__template").filter(pk=eid).first()
    if not row:
        return False
    return _fyp_phase4_proposal_scoped_visible(user, row.proposal, log)


def _fyp_supervisor_assignment_audit_visible(user, log) -> bool:
    if not _fyp_audit_extended():
        return False
    if getattr(log, "entity_type", None) != "FYPSupervisorAssignment":
        return False
    from apps.final_year_projects.models import FYPSupervisorAssignment, FYPTemplateProjectCoordinator
    from apps.final_year_projects import permissions as fyp_perm

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    row = FYPSupervisorAssignment.objects.select_related("template").filter(pk=eid).first()
    if not row:
        return False
    if not fyp_perm.user_may_view_template(user, row.template):
        return False
    if user.is_superuser:
        return True
    if row.supervisor_id == user.id:
        return True
    if fyp_perm.user_is_program_coordinator_for_template(user, row.template):
        return True
    if fyp_perm.user_is_upc_for_template(user, row.template):
        return True
    if row.template.created_by_id == user.id:
        return True
    return FYPTemplateProjectCoordinator.objects.filter(
        template=row.template, user=user, level=row.level
    ).exists()


def _ejada_cycle_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "EjadaCycle":
        return False
    from apps.ejada.models import EjadaCycle
    from apps.ejada import permissions as ejada_perm

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    cycle = EjadaCycle.objects.filter(pk=eid).first()
    if not cycle:
        return False
    return ejada_perm.user_may_view_ejada_cycle(user, cycle)


def _ejada_staff_plan_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "EjadaStaffPlan":
        return False
    from apps.ejada.models import EjadaStaffPlan
    from apps.ejada import permissions as ejada_perm

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    plan = EjadaStaffPlan.objects.select_related("cycle").filter(pk=eid).first()
    if not plan:
        return False
    return ejada_perm.user_may_view_staff_plan(user, plan)


def _ejada_key_result_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "EjadaKeyResult":
        return False
    from apps.ejada.models import EjadaKeyResult
    from apps.ejada import permissions as ejada_perm

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    kr = (
        EjadaKeyResult.objects.select_related("objective__staff_plan", "objective__staff_plan__cycle")
        .filter(pk=eid)
        .first()
    )
    if not kr:
        return False
    return ejada_perm.user_may_view_staff_plan(user, kr.objective.staff_plan)


def _ejada_evidence_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "EjadaEvidence":
        return False
    from apps.ejada.models import EjadaEvidence
    from apps.ejada import permissions as ejada_perm

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    evidence = (
        EjadaEvidence.objects.select_related("key_result__objective__staff_plan", "key_result__objective__staff_plan__cycle")
        .filter(pk=eid)
        .first()
    )
    if not evidence:
        return False
    return ejada_perm.user_may_view_staff_plan(user, evidence.key_result.objective.staff_plan)


def _invigilation_cycle_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "InvigilationCycle":
        return False
    from apps.exams_invigilation.models import InvigilationCycle
    from apps.exams_invigilation import permissions as inv_perm

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    cycle = InvigilationCycle.objects.filter(pk=eid).first()
    if not cycle:
        return False
    if inv_perm.user_may_manage_cycle(user, cycle):
        return True
    return inv_perm.user_may_view_published_cycle(user, cycle)


def _invigilation_extraction_run_audit_visible(user, log) -> bool:
    if getattr(log, "entity_type", None) != "PdfExtractionRun":
        return False
    from apps.exams_invigilation.models import PdfExtractionRun
    from apps.exams_invigilation import permissions as inv_perm

    try:
        eid = int(log.entity_id)
    except (TypeError, ValueError):
        return False
    run = PdfExtractionRun.objects.select_related("cycle").filter(pk=eid).first()
    if not run:
        return False
    return inv_perm.user_may_manage_cycle(user, run.cycle)


def _non_course_entity_audit_visible(user, log) -> bool:
    """Entity-specific audit visibility helpers (certificates, FYP, Ejada, etc.)."""
    if _certificate_request_audit_visible(user, log):
        return True
    if _advising_action_audit_visible(user, log):
        return True
    if _advisory_audit_run_audit_visible(user, log):
        return True
    if _department_resources_audit_visible(user, log):
        return True
    if _academic_operations_task_audit_visible(user, log):
        return True
    if _academic_operations_template_audit_visible(user, log):
        return True
    if _fyp_unit_cycle_audit_visible(user, log):
        return True
    if _fyp_template_audit_visible(user, log):
        return True
    if _fyp_project_workspace_audit_visible(user, log):
        return True
    if _fyp_fyppanelreview_audit_visible(user, log):
        return True
    if _fyp_proposal_student_audit_visible(user, log):
        return True
    if _fyp_correction_request_audit_visible(user, log):
        return True
    if _fyp_proposal_audit_visible(user, log):
        return True
    if _fyp_ai_review_audit_visible(user, log):
        return True
    if _fyp_coordinator_review_audit_visible(user, log):
        return True
    if _fyp_supervisor_assignment_audit_visible(user, log):
        return True
    if _ejada_cycle_audit_visible(user, log):
        return True
    if _ejada_staff_plan_audit_visible(user, log):
        return True
    if _ejada_key_result_audit_visible(user, log):
        return True
    if _ejada_evidence_audit_visible(user, log):
        return True
    if _invigilation_cycle_audit_visible(user, log):
        return True
    if _invigilation_extraction_run_audit_visible(user, log):
        return True
    return False


def _blank_scope_audit_log_visible(user, log, allowed) -> bool:
    """
    Legacy / blank ``scope_branch`` rows: resolve live delivery branch when safe, then
    branch-aware course-code matching or existing entity helpers.
    """
    resolved = resolve_audit_scope(log.entity_type, log.entity_id)
    if resolved.branch:
        return user_may_view_scoped_audit_log(user, log, scope=resolved)

    code = resolve_entity_to_course_code(log.entity_type, log.entity_id)
    if code is not None:
        return code in allowed

    return _non_course_entity_audit_visible(user, log)


def get_audit_logs_for_user(user, limit=200):
    """
    Return AuditLog entries filtered to the user's scope.

    Populated ``scope_branch`` rows use ``user_may_view_scoped_audit_log`` (no course-code fallback).
    Blank-scope rows use conservative legacy resolution (live entity branch when safe, then
    branch-aware course codes or entity-specific helpers).
    """
    allowed = get_allowed_course_codes_for_user(user)

    qs = AuditLog.objects.select_related("actor").order_by("-created_at")
    if user.is_superuser:
        return list(qs[:limit])

    out = []
    for log in qs:
        if len(out) >= limit:
            break
        stored_branch = normalize_branch_value(getattr(log, "scope_branch", None) or "")
        if stored_branch:
            if user_may_view_scoped_audit_log(user, log):
                out.append(log)
            continue
        if _blank_scope_audit_log_visible(user, log, allowed):
            out.append(log)
    return out


def user_can_view_audit_dashboard(user):
    """True if user is allowed to see the audit dashboard (policy: StaffProfile + effective role)."""
    return user_may_view_audit_dashboard(user)
