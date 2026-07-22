from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.final_results.models import (
    FinalResultsImport,
    FinalResultsLabActivityMark,
    FinalResultsLabEntryRequest,
    FinalResultsLabMark,
    FinalResultsOffering,
    FinalResultsRosterEntry,
    FinalResultsTheoryMark,
)
from apps.final_results.schemes import SCHEME_VERSION, bind_scheme_for_course
from apps.workflows.models import Task
from apps.workflows.audit_log import create_audit_log
from apps.accounts.role_resolution import user_effective_role_in
from apps.dashboard.audit_scope import get_allowed_course_codes_for_user

MAX_LAB_ACTIVITY_COUNT = 16


def approval_package_locked(offering: FinalResultsOffering) -> bool:
    """
    True when the v1 result package must not be edited (marks, dates, totals, notes,
    justifications, roster import), except via RETURNED_FOR_CORRECTION for the initiator.

    Includes intermediate AC/PC verified codes so those states are never writable by
    the lecturer if they appear in legacy data.
    """
    return offering.approval_status in {
        FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER,
        FinalResultsOffering.APPROVAL_AC_VERIFIED,
        FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC,
        FinalResultsOffering.APPROVAL_PC_VERIFIED,
        FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU,
        FinalResultsOffering.APPROVAL_APPROVED,
    }


def user_may_edit_smr_report_notes(user, offering: FinalResultsOffering) -> bool:
    """
    Observations/recommendations for the official SMR DOCX.

    Course coordinator or legacy creator may edit until the package is fully approved,
    including while the approval workflow is in progress.
    """
    from apps.final_results.section_access import user_is_course_coordinator

    if not user or not getattr(user, "is_authenticated", False):
        return False
    if offering.approval_status == FinalResultsOffering.APPROVAL_APPROVED:
        return False
    if getattr(user, "is_superuser", False):
        return True
    if user_is_course_coordinator(user, offering):
        return True
    if not offering.source_cdp_id and offering.created_by_id == user.id:
        return True
    return False


def user_may_pc_act_on_final_results_offering(user, offering: FinalResultsOffering) -> bool:
    """Assigned PC/Deputy PC when set; otherwise legacy scoped Program Coordinator."""
    from apps.final_results.final_results_pc_approval import (
        user_may_act_as_final_results_pc_assignee,
    )

    return user_may_act_as_final_results_pc_assignee(user, offering)


def user_may_hou_act_on_final_results_offering(user, offering: FinalResultsOffering) -> bool:
    """Head of Unit role plus catalog scope for this course."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not user_effective_role_in(user, "HOU"):
        return False
    codes = get_allowed_course_codes_for_user(user)
    return offering.course.code in codes


def user_may_final_approve_final_results_offering(user, offering: FinalResultsOffering) -> bool:
    """
    Whether ``user`` may complete the final approval step for ``offering``.

    When ``final_approver_assigned_to`` is set, only that assignee (or superuser) may act.
    Otherwise legacy in-scope HoU behavior applies. The workflow submitter may never approve.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False

    from apps.accounts.final_approver import get_workflow_submitter

    submitter = get_workflow_submitter(offering)
    if submitter and submitter.pk == user.pk:
        return False

    if offering.final_approver_assigned_to_id:
        if getattr(user, "is_superuser", False):
            return True
        return offering.final_approver_assigned_to_id == user.pk

    return user_may_hou_act_on_final_results_offering(user, offering)


def final_approval_stage_title(offering: FinalResultsOffering) -> str:
    """Signature trail / UI label for the final approval stage."""
    if offering.final_approver_assigned_to_id:
        return "Final Approver"
    return "Head of Unit"


def signature_trail_context(offering: FinalResultsOffering) -> list[dict]:
    """
    Rows for the offering detail signature trail (badges: pending / signed / approved / waiting).
    """
    st = offering.approval_status

    def _who(u):
        if not u:
            return ""
        return (u.get_full_name() or u.username or "").strip()

    def _when(dt):
        if not dt:
            return ""
        try:
            return timezone.localtime(dt).strftime("%Y-%m-%d %H:%M")
        except Exception:
            return ""

    # Lecturer / initiator
    lec_badge = "signed" if offering.lecturer_signed_at else "pending"
    rows = [
        {
            "key": "lecturer",
            "title": "Course Coordinator",
            "badge": lec_badge,
            "when": _when(offering.lecturer_signed_at),
            "who": _who(offering.lecturer_signed_by),
        }
    ]

    # AC verifier (legacy path only — hidden for new direct-to-PC submissions)
    ac_trail_visible = (
        st == FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER
        or bool(offering.ac_verifier_id or offering.ac_verified_at or offering.submitted_to_ac_at)
    )
    if ac_trail_visible:
        if st == FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER:
            ac_badge = "pending" if not offering.ac_verified_at else "signed"
        elif offering.ac_verified_at:
            ac_badge = "signed"
        else:
            ac_badge = "waiting"
        rows.append(
            {
                "key": "ac",
                "title": "Assessment Committee Verifier",
                "badge": ac_badge,
                "when": _when(offering.ac_verified_at),
                "who": _who(offering.ac_verified_by),
            }
        )

    # Program Coordinator
    if st in (
        FinalResultsOffering.APPROVAL_DRAFT,
        FinalResultsOffering.APPROVAL_RETURNED_FOR_CORRECTION,
        FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER,
    ):
        if offering.pc_signed_at:
            pc_badge = "signed"
        else:
            pc_badge = "waiting"
    elif st == FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC:
        pc_badge = "pending" if not offering.pc_signed_at else "signed"
    else:
        pc_badge = "signed" if offering.pc_signed_at else "waiting"
    rows.append(
        {
            "key": "pc",
            "title": "Program Coordinator",
            "badge": pc_badge,
            "when": _when(offering.pc_signed_at),
            "who": _who(offering.pc_signed_by),
        }
    )

    # HoU
    if st == FinalResultsOffering.APPROVAL_APPROVED:
        hou_badge = "approved"
    elif st == FinalResultsOffering.APPROVAL_SUBMITTED_TO_HOU:
        hou_badge = "pending" if not offering.hou_approved_at else "approved"
    else:
        hou_badge = "waiting"
    rows.append(
        {
            "key": "hou",
            "title": final_approval_stage_title(offering),
            "badge": hou_badge,
            "when": _when(offering.hou_approved_at),
            "who": _who(offering.hou_approved_by),
        }
    )

    return rows


def _audit(actor, action: str, entity_type: str, entity_id, before=None, after=None):
    create_audit_log(
        actor,
        action,
        entity_type,
        entity_id,
        before=before,
        after=after,
    )


def audit_final_results_offering(actor, action: str, offering: FinalResultsOffering, *, before=None, after=None):
    """Central dashboard AuditLog row for Course Grade Analysis (scoped by offering.course)."""
    create_audit_log(
        actor,
        action,
        "FinalResultsOffering",
        offering.pk,
        before=before,
        after=after,
    )


def ensure_assessment_scheme(offering: FinalResultsOffering) -> dict:
    """
    Persist the smallest sound assessment scheme snapshot on the offering.

    v1: just distinguishes whether the course has practical hours (lab) or not.
    We don't calculate totals here; we store component weights + enabled flags so
    later phases can drive UI and validations consistently.
    """
    existing = offering.assessment_scheme_json if isinstance(offering.assessment_scheme_json, dict) else {}
    if (
        existing.get("version") == SCHEME_VERSION
        and (existing.get("course_type") or {}).get("type_no")
        and existing.get("components")
    ):
        return existing

    scheme = bind_scheme_for_course(course=offering.course)
    offering.assessment_scheme_json = scheme
    offering.save()
    return scheme


def ensure_blank_mark_records_for_offering(offering: FinalResultsOffering) -> tuple[int, int]:
    """
    Ensure every roster entry has a TheoryMark and LabMark record.
    Returns (theory_created, lab_created).
    """
    roster_ids = list(offering.roster_entries.values_list("id", flat=True))
    if not roster_ids:
        return 0, 0

    existing_theory = set(
        FinalResultsTheoryMark.objects.filter(roster_entry_id__in=roster_ids).values_list("roster_entry_id", flat=True)
    )
    existing_lab = set(
        FinalResultsLabMark.objects.filter(roster_entry_id__in=roster_ids).values_list("roster_entry_id", flat=True)
    )
    theory_to_create = [FinalResultsTheoryMark(roster_entry_id=r) for r in roster_ids if r not in existing_theory]
    lab_to_create = [FinalResultsLabMark(roster_entry_id=r) for r in roster_ids if r not in existing_lab]
    if theory_to_create:
        FinalResultsTheoryMark.objects.bulk_create(theory_to_create)
    if lab_to_create:
        FinalResultsLabMark.objects.bulk_create(lab_to_create)

    # If scheme enables lab activities, create default activity slots per student.
    scheme = ensure_assessment_scheme(offering)
    lab_enabled = bool(((scheme.get("components") or {}).get("lab") or {}).get("enabled"))
    activity_cfg = (((scheme.get("components") or {}).get("lab") or {}).get("items") or {}).get("lab_activity") or {}
    activity_enabled = bool(activity_cfg.get("enabled"))
    try:
        activity_count = int(activity_cfg.get("activity_count") or 0)
    except Exception:
        activity_count = 0

    if lab_enabled and activity_enabled and activity_count > 0:
        lab_marks = list(
            FinalResultsLabMark.objects.filter(roster_entry_id__in=roster_ids).values_list("id", flat=True)
        )
        if lab_marks:
            existing_pairs = set(
                FinalResultsLabActivityMark.objects.filter(lab_mark_id__in=lab_marks).values_list(
                    "lab_mark_id", "activity_no"
                )
            )
            to_act_create: list[FinalResultsLabActivityMark] = []
            for lm_id in lab_marks:
                for n in range(1, activity_count + 1):
                    key = (lm_id, n)
                    if key in existing_pairs:
                        continue
                    to_act_create.append(FinalResultsLabActivityMark(lab_mark_id=lm_id, activity_no=n))
            if to_act_create:
                FinalResultsLabActivityMark.objects.bulk_create(to_act_create)

    return len(theory_to_create), len(lab_to_create)


def set_lab_activity_count(offering: FinalResultsOffering, requested_count: int) -> int:
    scheme = ensure_assessment_scheme(offering)
    items = (((scheme.get("components") or {}).get("lab") or {}).get("items") or {})
    activity_cfg = items.get("lab_activity") or {}
    if not activity_cfg.get("enabled"):
        return 0

    count = max(1, min(int(requested_count or 0), MAX_LAB_ACTIVITY_COUNT))
    activity_cfg["activity_count"] = count
    offering.assessment_scheme_json = scheme
    offering.save(update_fields=["assessment_scheme_json", "updated_at"])

    ensure_blank_mark_records_for_offering(offering)
    FinalResultsLabActivityMark.objects.filter(
        lab_mark__roster_entry__offering=offering,
        activity_no__gt=count,
    ).delete()
    return count


def user_may_mutate_offering(user, offering: FinalResultsOffering) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if offering.created_by_id != user.id:
        return False
    if approval_package_locked(offering):
        return False
    return True


def _canonical_engineering_unit_key(label: str) -> str:
    """
    Normalize unit labels so catalog vs committee rows match despite punctuation variants
    (e.g. '&' vs 'and', commas, duplicate spaces).
    """
    s = (label or "").strip().lower()
    s = s.replace("&", " and ")
    s = re.sub(r"[\s,]+", " ", s)
    return s.strip()


def offering_delivery_branch(offering: FinalResultsOffering) -> str:
    """Campus branch for AC committee resolution: offering branch first, then legacy creator profile."""
    branch = (offering.branch or "").strip()
    if branch:
        return branch
    from apps.accounts.models import StaffProfile

    initiator_profile = StaffProfile.objects.filter(user_id=offering.created_by_id).first()
    return (getattr(initiator_profile, "branch", "") or "").strip()


def get_assessment_committee_verifiers_for_offering(offering: FinalResultsOffering):
    """
    Resolve eligible Assessment Committee verifiers for this offering.
    Committee is scoped to UNIT; unit labels are matched after normalization (case,
    '&' vs 'and', spacing).

    Uses offering.branch when set (e.g. from source CDP). Legacy offerings with blank
    branch fall back to the creator StaffProfile.branch. Course.branch is not used.
    """
    from apps.accounts.models import Committee, CommitteeMembership, StaffProfile

    course_unit = (offering.course.unit or "").strip()
    if not course_unit:
        return []

    initiator_profile = StaffProfile.objects.filter(user_id=offering.created_by_id).first()
    branch = offering_delivery_branch(offering)

    target_keys = {_canonical_engineering_unit_key(course_unit)}
    if initiator_profile:
        iu = (initiator_profile.unit or "").strip()
        if iu:
            target_keys.add(_canonical_engineering_unit_key(iu))

    base_qs = Committee.objects.filter(
        name__iexact="Assessment Committee",
        scope_level="UNIT",
        active=True,
    )
    if branch:
        candidates = list(base_qs.filter(branch__iexact=branch).order_by("id"))
    else:
        candidates = list(base_qs.order_by("branch", "id"))

    committee = None
    for c in candidates:
        if _canonical_engineering_unit_key(c.unit) in target_keys:
            committee = c
            break

    if not committee:
        return []

    memberships = (
        CommitteeMembership.objects.filter(committee=committee)
        .select_related("staff_profile", "staff_profile__user")
        .order_by("role", "staff_profile__name")
    )
    # Accept both MEMBER and HEAD as eligible verifiers.
    return [m.staff_profile for m in memberships if getattr(m.staff_profile, "user", None) is not None]


def user_may_view_offering(user, offering: FinalResultsOffering) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    # Initiator keeps read access while approval locks edits (mutate is false in locked stages).
    if offering.created_by_id == user.id:
        return True
    if user_may_mutate_offering(user, offering):
        return True
    from apps.final_results.section_access import get_user_cga_allowed_sections, user_is_course_coordinator

    if user_is_course_coordinator(user, offering):
        return True
    allowed = get_user_cga_allowed_sections(user, offering)
    if allowed:
        return True
    # Selected Assessment Committee verifier can view for approval.
    sp = getattr(user, "staff_profile", None)
    if sp and offering.ac_verifier_id and offering.ac_verifier_id == sp.id:
        return True
    if offering.pc_assigned_to_id == user.id:
        from apps.accounts.deputy_pc import user_is_deputy_pc

        if user_effective_role_in(user, "PROGRAM_COORDINATOR") or user_is_deputy_pc(user):
            return True
    if offering.final_approver_assigned_to_id == user.id:
        return True
    if not user_effective_role_in(user, "PROGRAM_COORDINATOR", "HOU", "HOD"):
        return False
    allowed_codes = get_allowed_course_codes_for_user(user)
    return offering.course.code in allowed_codes


def offering_has_entered_marks(offering: FinalResultsOffering) -> bool:
    roster_qs = FinalResultsRosterEntry.objects.filter(offering=offering)
    if not roster_qs.exists():
        return False

    theory_entered = FinalResultsTheoryMark.objects.filter(
        roster_entry__offering=offering
    ).filter(
        Q(test1_mark__isnull=False)
        | Q(mid_mark__isnull=False)
        | Q(test2_mark__isnull=False)
        | Q(final_exam_mark__isnull=False)
    )
    if theory_entered.exists():
        return True

    lab_entered = FinalResultsLabMark.objects.filter(
        roster_entry__offering=offering
    ).filter(
        Q(lab_mid_assessment_mark__isnull=False)
        | Q(lab_final_assessment_mark__isnull=False)
    )
    if lab_entered.exists():
        return True

    return FinalResultsLabActivityMark.objects.filter(
        lab_mark__roster_entry__offering=offering,
        mark__isnull=False,
    ).exists()


def user_may_edit_lab_marks_via_task(user, offering: FinalResultsOffering, task: Task | None) -> bool:
    if user_may_mutate_offering(user, offering):
        return True
    if approval_package_locked(offering):
        return False
    if not user or not getattr(user, "is_authenticated", False) or task is None:
        return False
    if task.assigned_to_id != user.id or task.workflow_id != offering.workflow_id:
        return False
    if task.task_type != "FINAL_RESULTS_LAB_ENTRY":
        return False
    if task.status in {"DONE", "REJECTED"}:
        return False
    req = getattr(task, "final_results_lab_entry_request", None)
    return bool(req and req.offering_id == offering.id and req.assigned_to_id == user.id)


def active_lab_entry_requests_for_offering(offering: FinalResultsOffering):
    return FinalResultsLabEntryRequest.objects.filter(
        offering=offering,
        status__in=[
            FinalResultsLabEntryRequest.STATUS_SENT,
            FinalResultsLabEntryRequest.STATUS_IN_PROGRESS,
        ],
    )


@transaction.atomic
def create_lab_entry_request(*, offering: FinalResultsOffering, requested_by, assigned_to):
    existing_open = active_lab_entry_requests_for_offering(offering).select_related("assigned_to").first()
    if existing_open:
        raise ValueError(
            f"Lab entry request is already open with {existing_open.assigned_to.get_full_name() or existing_open.assigned_to.username}."
        )
    if assigned_to.id == offering.created_by_id:
        raise ValueError("Select another staff member to handle lab entries.")

    task = Task.objects.create(
        workflow=offering.workflow,
        task_type="FINAL_RESULTS_LAB_ENTRY",
        title=f"Lab marks entry · {offering.course.code}",
        status="TODO",
        assigned_to=assigned_to,
        payload={"final_results_offering_id": offering.id},
    )
    req = FinalResultsLabEntryRequest.objects.create(
        offering=offering,
        task=task,
        requested_by=requested_by,
        assigned_to=assigned_to,
        status=FinalResultsLabEntryRequest.STATUS_SENT,
    )
    task.payload = {
        **(task.payload or {}),
        "final_results_lab_entry_request_id": req.id,
    }
    task.save(update_fields=["payload", "updated_at"])
    _audit(requested_by, "TASK_CREATED", "Task", task.id, after={"task_type": task.task_type, "assigned_to": assigned_to.id})
    _audit(
        requested_by,
        "FINAL_RESULTS_LAB_ENTRY_SENT",
        "FinalResultsLabEntryRequest",
        req.id,
        after={"offering_id": offering.id, "assigned_to": assigned_to.id, "task_id": task.id},
    )
    return req


@transaction.atomic
def mark_lab_entry_request_opened(*, task: Task, user) -> FinalResultsLabEntryRequest | None:
    req = getattr(task, "final_results_lab_entry_request", None)
    if not req or req.assigned_to_id != user.id:
        return None
    changed = False
    before = {"task_status": task.status, "request_status": req.status}
    if task.status == "TODO":
        task.status = "DOING"
        task.save(update_fields=["status", "updated_at"])
        changed = True
    if req.status == FinalResultsLabEntryRequest.STATUS_SENT:
        req.status = FinalResultsLabEntryRequest.STATUS_IN_PROGRESS
        if req.opened_at is None:
            req.opened_at = timezone.now()
        req.save(update_fields=["status", "opened_at", "updated_at"])
        changed = True
    if changed:
        _audit(
            user,
            "FINAL_RESULTS_LAB_ENTRY_OPENED",
            "FinalResultsLabEntryRequest",
            req.id,
            before=before,
            after={"task_status": task.status, "request_status": req.status},
        )
    return req


@transaction.atomic
def complete_lab_entry_request(*, task: Task, user) -> FinalResultsLabEntryRequest | None:
    req = getattr(task, "final_results_lab_entry_request", None)
    if not req or req.assigned_to_id != user.id:
        return None
    now = timezone.now()
    before = {"task_status": task.status, "request_status": req.status}
    req.status = FinalResultsLabEntryRequest.STATUS_RETURNED
    req.returned_at = now
    req.save(update_fields=["status", "returned_at", "updated_at"])
    task.status = "DONE"
    task.completed_at = now
    task.save(update_fields=["status", "completed_at", "updated_at"])
    _audit(user, "TASK_COMPLETED", "Task", task.id, before={"status": before["task_status"]}, after={"status": task.status})
    _audit(
        user,
        "FINAL_RESULTS_LAB_ENTRY_RETURNED",
        "FinalResultsLabEntryRequest",
        req.id,
        before=before,
        after={"task_status": task.status, "request_status": req.status, "returned_at": now.isoformat()},
    )
    return req


def _decimal_or_none(raw: Any) -> Decimal | None:
    if raw is None or raw == "":
        return None
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        return None


@transaction.atomic
def replace_canonical_roster_from_import(import_obj: FinalResultsImport) -> int:
    """
    Delete existing roster entries for the offering and create from import_obj.parsed_rows_json.
    Returns number of rows created.
    """
    offering = import_obj.offering
    raw_rows: list[dict[str, Any]] = import_obj.parsed_rows_json or []
    # Last occurrence wins if JSON contains duplicate student numbers
    by_sid: dict[str, dict[str, Any]] = {}
    for r in raw_rows:
        sid = str(r.get("student_number") or "").strip()
        if sid:
            by_sid[sid] = r
    rows = list(by_sid.values())
    to_create: list[FinalResultsRosterEntry] = []
    for r in rows:
        sid = str(r.get("student_number") or "").strip()
        name = str(r.get("student_name") or "").strip()
        if not sid or not name:
            continue
        to_create.append(
            FinalResultsRosterEntry(
                offering=offering,
                student_number=sid,
                student_name=name,
                section_number=str(r.get("section_number") or "").strip(),
                absent_percentage=_decimal_or_none(r.get("absent_percentage")),
            )
        )
    if not to_create:
        raise ValueError("No valid roster rows to import (student number and name required).")
    FinalResultsRosterEntry.objects.filter(offering=offering).delete()
    FinalResultsRosterEntry.objects.bulk_create(to_create)
    ensure_assessment_scheme(offering)
    ensure_blank_mark_records_for_offering(offering)
    offering.status = FinalResultsOffering.STATUS_ROSTER_READY
    offering.save()
    import_obj.status = FinalResultsImport.STATUS_CONFIRMED
    import_obj.save()
    return len(to_create)


# Phase CGA-2A: section ownership / coordinator identity (helpers only; views migrate later).
from apps.final_results.section_access import (  # noqa: E402
    get_course_coordinator_display_name,
    get_course_coordinator_for_offering,
    get_course_lecturer_names_display,
    get_course_lecturer_users_ordered,
    get_cdp_assigned_sections_for_user,
    get_cdp_section_lecturer_assignments,
    get_section_lecturer_display_name,
    get_user_cga_allowed_sections,
    normalize_section_label,
    offering_requires_section_contributions,
    user_display_name,
    user_is_course_coordinator,
    user_may_enter_marks_for_roster_entry,
    user_may_enter_marks_for_section,
    user_may_manage_offering,
)
from apps.final_results.section_contributions import (  # noqa: E402
    confirm_section_contribution,
    get_section_contribution,
    get_section_contribution_for_user_section,
    get_section_contributions_for_offering,
    offering_section_status_summary,
    offering_sections_ready_for_coordinator_submit,
    return_section_contribution,
    section_contribution_editable_by_lecturer,
    submit_section_to_coordinator,
    sync_section_contributions,
    user_may_access_marks_entry,
    user_may_edit_marks_for_roster_entry,
    user_may_review_section_contribution,
    user_may_submit_offering_for_approval,
    user_may_submit_offering_to_ac,
    user_may_submit_section_to_coordinator,
)

__all__ = [
    "confirm_section_contribution",
    "get_course_coordinator_display_name",
    "get_course_coordinator_for_offering",
    "get_course_lecturer_names_display",
    "get_course_lecturer_users_ordered",
    "get_cdp_assigned_sections_for_user",
    "get_cdp_section_lecturer_assignments",
    "get_section_contribution",
    "get_section_contribution_for_user_section",
    "get_section_contributions_for_offering",
    "get_section_lecturer_display_name",
    "get_user_cga_allowed_sections",
    "normalize_section_label",
    "offering_requires_section_contributions",
    "offering_section_status_summary",
    "offering_sections_ready_for_coordinator_submit",
    "return_section_contribution",
    "section_contribution_editable_by_lecturer",
    "submit_section_to_coordinator",
    "sync_section_contributions",
    "user_display_name",
    "user_is_course_coordinator",
    "user_may_access_marks_entry",
    "user_may_edit_marks_for_roster_entry",
    "user_may_enter_marks_for_roster_entry",
    "user_may_enter_marks_for_section",
    "user_may_manage_offering",
    "user_may_review_section_contribution",
    "user_may_submit_offering_for_approval",
    "user_may_submit_offering_to_ac",
    "user_may_submit_section_to_coordinator",
]
