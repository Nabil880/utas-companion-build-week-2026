"""Course / reviewer choice data for Course Audit UI."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.contrib.auth.models import User
from django.db.models import QuerySet

from apps.accounts.approval_candidates import (
    TARGET_ROLE_DEPUTY_PC,
    candidate_staff_for_workflow_selection,
    program_coordinator_candidates_for_record,
)
from apps.accounts.deputy_pc import user_is_deputy_pc
from apps.accounts.pc_initiator_routing import (
    pc_stage_candidates_for_submit,
    pc_stage_requires_deputy_assignee,
    selected_role_for_pc_stage_user,
    validate_pc_stage_assignee,
)
from apps.accounts.models import Committee, CommitteeMembership
from apps.cdp_builder.access import approved_cdps_for_course_audit
from apps.course_audit.models import CourseAuditRequest

UserModel = get_user_model()

CA_NO_DEPUTY_PC_MESSAGE = (
    "No Deputy Program Coordinator is available for this specialization. "
    "Ask the Head of Unit to update Program Coordination."
)
CA_INVALID_DEPUTY_PC_MESSAGE = (
    "Select a valid Deputy Program Coordinator for this course audit."
)
CA_INVALID_PC_MESSAGE = (
    "Select a Program Coordinator from the scoped list for this branch."
)
CA_PC_EMPTY_CANDIDATES_MESSAGE = (
    "No Program Coordinator is available for this branch. Contact your administrator."
)
CA_DEPUTY_PC_LABEL = "Deputy Program Coordinator"
CA_PC_LABEL = "Program Coordinator"
CA_DEPUTY_PC_HELPER = (
    "Because you are the Program Coordinator for this course audit, select the "
    "Deputy Program Coordinator to avoid self-approval."
)
CA_PC_HELPER = "Select the Program Coordinator for this branch."


def _approved_cdp_picker_label(doc) -> str:
    branch_prefix = f"{doc.branch} · " if doc.branch else ""
    return (
        f"{branch_prefix}{doc.course_code} — {doc.course_title} · "
        f"{doc.semester} · {doc.academic_year} · Rev {doc.revision}"
    )


def audit_course_choice_dicts(user) -> list[dict]:
    """
    Approved CDPs the user may use for Course Audit, de-duplicated by document id.
    Each item includes the exact approved CDP id so Course Audit can bind to one source record.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return []
    docs = list(approved_cdps_for_course_audit(user))
    if not docs:
        return []
    out = []
    seen_ids: set[int] = set()
    for doc in docs:
        if doc.id in seen_ids:
            continue
        seen_ids.add(doc.id)
        out.append(
            {
                "id": doc.id,
                "code": (doc.course_code or "").strip(),
                "label": _approved_cdp_picker_label(doc),
            }
        )
    return out


def audit_course_choices_json(user) -> str:
    """JSON array for Alpine approved-CDP dropdown."""
    return json.dumps(audit_course_choice_dicts(user))


def program_coordinator_users_for_audit(req: CourseAuditRequest) -> QuerySet[User]:
    """Branch- and record-scoped Program Coordinators for owner PC selection."""
    return program_coordinator_candidates_for_record(req)


def pc_stage_users_for_audit(
    req: CourseAuditRequest,
    submitter,
) -> QuerySet[User]:
    """PC-stage assignee candidates for Send to PC (Deputy path when submitter is scoped PC)."""
    return pc_stage_candidates_for_submit(req, submitter)


def validate_pc_assignee_for_audit(req: CourseAuditRequest, submitter, user_id):
    return validate_pc_stage_assignee(req, submitter, user_id)


def pc_stage_submit_error_for_audit(req: CourseAuditRequest, submitter, user_id) -> str | None:
    if pc_stage_requires_deputy_assignee(req, submitter):
        if not pc_stage_candidates_for_submit(req, submitter).exists():
            return CA_NO_DEPUTY_PC_MESSAGE
        if not validate_pc_stage_assignee(req, submitter, user_id):
            return CA_INVALID_DEPUTY_PC_MESSAGE
        return None
    if not pc_stage_candidates_for_submit(req, submitter).exists():
        return CA_PC_EMPTY_CANDIDATES_MESSAGE
    if not validate_pc_stage_assignee(req, submitter, user_id):
        return CA_INVALID_PC_MESSAGE
    return None


def deputy_pc_users_for_audit(actor, req: CourseAuditRequest) -> QuerySet[User]:
    """In-scope Deputy Program Coordinators the assigned PC may delegate to."""
    return candidate_staff_for_workflow_selection(
        actor,
        "course_audit",
        req,
        TARGET_ROLE_DEPUTY_PC,
    )


def pc_assignee_is_deputy_pc(req: CourseAuditRequest) -> bool:
    assignee = getattr(req, "pc_assigned_to", None)
    return bool(assignee and user_is_deputy_pc(assignee))


def _normalize_unit(value: str) -> str:
    if not value:
        return ""
    v = value.lower()
    for ch in [",", ".", "&", "/"]:
        v = v.replace(ch, " ")
    for token in ["engineering", "unit", "department", "and", "of"]:
        v = v.replace(token, " ")
    alias_map = {
        "eece": "electrical electronics computer",
        "electrical electronics engineering": "electrical electronics computer",
        "electrical electronics computer engineering": "electrical electronics computer",
        "electrical and electronics engineering": "electrical electronics computer",
        "electrical electronics  computer": "electrical electronics computer",
        "mce": "mechanical chemical",
        "cae": "civil architectural",
    }
    v = " ".join(v.split())
    return alias_map.get(v, v)


def _unit_values_match(left: str, right: str) -> bool:
    left_norm = _normalize_unit(left)
    right_norm = _normalize_unit(right)
    if not left_norm or not right_norm:
        return False
    return left_norm == right_norm or left_norm in right_norm or right_norm in left_norm


def _unit_level_curriculum_committee_for_audit(req: CourseAuditRequest) -> Committee | None:
    course = getattr(req, "course", None)
    creator_profile = getattr(getattr(req, "created_by", None), "staff_profile", None)
    unit = ((getattr(course, "unit", None) or "").strip() or (getattr(creator_profile, "unit", None) or "").strip())
    branch = req.audit_delivery_branch_for_scoping()
    if not unit:
        return None
    qs = Committee.objects.filter(
        name="Curriculum Committee",
        scope_level="UNIT",
        active=True,
    )
    if branch:
        qs = qs.filter(branch__iexact=branch)
    for committee in qs.order_by("name", "branch", "unit"):
        if _unit_values_match(unit, committee.unit):
            return committee
    return None


def cc_users_for_audit(req: CourseAuditRequest) -> QuerySet[User]:
    committee = _unit_level_curriculum_committee_for_audit(req)
    if not committee:
        return UserModel.objects.none()
    sp_ids = CommitteeMembership.objects.filter(
        committee=committee,
        staff_profile__user__is_active=True,
    ).values_list("staff_profile__user_id", flat=True)
    return (
        UserModel.objects.filter(pk__in=sp_ids, is_active=True)
        .select_related("staff_profile")
        .order_by("first_name", "last_name", "username")
    )


def user_choice_label(u: User) -> str:
    sp = getattr(u, "staff_profile", None)
    if sp and getattr(sp, "name", None) and str(sp.name).strip():
        return f"{sp.name.strip()} ({u.username})"
    full = (u.get_full_name() or "").strip()
    if full:
        return f"{full} ({u.username})"
    return u.username


def user_choices_json(users: QuerySet[User]) -> list[dict]:
    return [{"id": u.pk, "label": user_choice_label(u)} for u in users]
