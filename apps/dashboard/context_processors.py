from django.conf import settings

from apps.accounts.display import get_staff_display_name
from apps.accounts.role_policy import (
    can_manage_department_resources,
    has_staff_profile,
    user_may_access_certificates_module,
    user_may_manage_academic_operations,
    user_may_see_admin_menu_link,
    user_may_run_advisory_audit,
    user_may_use_advising,
    user_may_use_course_audit,
    user_may_use_final_year_projects,
)
from apps.certificates.policy import certificates_dashboard_attention_count
from apps.accounts.role_resolution import get_effective_role
from apps.observatory.services.scope_constellation import observatory_overview_allowed
from apps.ejada.permissions import (
    user_has_ejada_hou_approval_tasks,
    user_has_ejada_reviewer_work,
    user_has_ejada_staff_plans,
    user_may_manage_ejada_cycles,
)
from apps.exams_invigilation import permissions as invigilation_permissions
from apps.final_results.cims_verification import user_may_view_cims_ac_head_table
from apps.accounts.program_coordination import user_may_access_manage_program_coordination_page

from apps.academic_operations import services as academic_ops_services
from apps.accounts.saved_signature import (
    user_can_manage_saved_approval_signature,
    user_has_active_saved_signature,
)

from .audit_scope import user_can_view_audit_dashboard


def _get_staff_profile(user):
    if not user or not getattr(user, "is_authenticated", False):
        return None
    return getattr(user, "staff_profile", None)


def _user_has_admin_menu_role(user):
    """True if user may see Admin link (policy: superuser or StaffProfile + PC/HoU/HoD/CHIEF_T)."""
    return user_may_see_admin_menu_link(user)


def dashboard_context(request):
    """Add can_view_audit_dashboard, can_see_admin_link, and header unit/role for menu/dashboard."""
    user = getattr(request, "user", None)
    profile = _get_staff_profile(user)
    eff = get_effective_role(user)
    role_name = eff.name if eff else ""
    # For header, show unit; we now also have department on StaffProfile but keep header as unit for consistency.
    unit = profile.unit if profile else ""
    nsum = academic_ops_services.build_academic_operations_notification_summary(user)
    return {
        "can_view_audit_dashboard": user_can_view_audit_dashboard(user),
        "can_see_admin_link": _user_has_admin_menu_role(user),
        "can_use_course_audit": user_may_use_course_audit(user),
        "can_use_final_year_projects": user_may_use_final_year_projects(user),
        "fyp_advanced_workflow": getattr(settings, "FYP_ENABLE_ADVANCED_WORKFLOW", False),
        "fyp_supervisor_proposals": getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False),
        "fyp_panel_review": getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False),
        "fyp_student_assignment": getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False),
        "fyp_hou_approval": getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False),
        "fyp_ai_proposal_review": getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False),
        "fyp_coordinator_proposal_review": getattr(
            settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False
        ),
        "can_use_advising": user_may_use_advising(user),
        "can_run_advisory_audit": user_may_run_advisory_audit(user),
        "can_manage_academic_operations": user_may_manage_academic_operations(user),
        "can_view_academic_operations_board": has_staff_profile(user),
        "can_manage_department_resources": can_manage_department_resources(user),
        "academic_ops_unread_count": nsum["unread_count"],
        "academic_ops_overdue_count": nsum["overdue_count"],
        "academic_ops_due_soon_count": nsum["due_soon_count"],
        "academic_ops_total_attention_count": nsum["total_attention_count"],
        "academic_ops_has_notifications": nsum["has_any_notifications"],
        "header_unit": unit,
        "header_role_name": role_name,
        "header_display_name": get_staff_display_name(user)
        if user and getattr(user, "is_authenticated", False)
        else "",
        "can_use_certificates_module": user_may_access_certificates_module(user),
        "certificates_attention_count": certificates_dashboard_attention_count(user),
        "can_use_observatory": observatory_overview_allowed(user),
        "can_manage_ejada_cycles": user_may_manage_ejada_cycles(user),
        "can_use_ejada_workspace": user_has_ejada_staff_plans(user),
        "can_use_ejada_reviewer": user_has_ejada_reviewer_work(user),
        "can_use_ejada_hou_review": user_has_ejada_hou_approval_tasks(user),
        "can_use_exams_invigilation": invigilation_permissions.user_may_access_module(user),
        "can_manage_invigilation_cycles": invigilation_permissions.user_may_manage_invigilation_cycles(user),
        "has_my_invigilation_duties": invigilation_permissions.user_has_my_duties(user),
        "can_view_cims_ac_head_verified_results": user_may_view_cims_ac_head_table(user),
        "can_manage_saved_approval_signature": user_can_manage_saved_approval_signature(user),
        "has_active_saved_approval_signature": user_has_active_saved_signature(user),
        "can_manage_program_coordination": user_may_access_manage_program_coordination_page(user),
    }
