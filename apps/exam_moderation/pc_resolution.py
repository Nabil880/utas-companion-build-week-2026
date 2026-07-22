"""Resolve Program Coordinator for exam moderation by course specialization (branch-scoped)."""

from __future__ import annotations

from types import SimpleNamespace

from django.contrib.auth.models import User

from apps.accounts.approval_candidates import (
    extract_record_scope,
    program_coordinator_candidates_for_record,
)
from apps.accounts.deputy_pc import user_is_deputy_pc
from apps.accounts.models import Role, StaffProfile, UserRole
from apps.accounts.pc_initiator_routing import (
    pc_stage_candidates_for_submit,
    pc_stage_requires_deputy_assignee,
    selected_role_for_pc_stage_user,
)
from apps.accounts.role_resolution import get_first_user_for_role_key
from apps.catalog.models import Course

from .models import ExamModerationRequest

EM_NO_DEPUTY_PC_MESSAGE = (
    "No Deputy Program Coordinator is available for this specialization. "
    "Ask the Head of Unit to update Program Coordination."
)


def _normalize_specialization(value: str) -> str:
    if not value:
        return ""
    v = value.lower()
    for ch in [",", ".", "&", "/"]:
        v = v.replace(ch, " ")
    return " ".join(v.split())


def _normalize_unit(value: str) -> str:
    if not value:
        return ""
    v = value.lower()
    for ch in [",", ".", "&"]:
        v = v.replace(ch, " ")
    for token in ["engineering", "unit", "department"]:
        v = v.replace(token, " ")
    return " ".join(v.split())


def _specialization_matches(pc_spec: str, course_spec: str) -> bool:
    left = (pc_spec or "").strip()
    right = (course_spec or "").strip()
    if not left or not right:
        return False
    if left == right:
        return True
    ln = _normalize_specialization(left)
    rn = _normalize_specialization(right)
    return ln == rn or ln in rn or rn in ln


def _unit_labels_match(target_unit: str, candidate_unit: str) -> bool:
    target = _normalize_unit(target_unit)
    candidate = _normalize_unit(candidate_unit)
    if not target or not candidate:
        return False
    return target == candidate or target in candidate or candidate in target


def _iter_program_coordinator_profiles():
    """StaffProfile-first, stable pk order (matches role_resolution convention)."""
    role = Role.objects.filter(key="PROGRAM_COORDINATOR").first()
    if not role:
        return
    seen: set[int] = set()
    for sp in StaffProfile.objects.filter(role=role).select_related("user").order_by("pk"):
        if sp.user_id and sp.user.is_active and sp.user_id not in seen:
            seen.add(sp.user_id)
            yield sp
    for ur in UserRole.objects.filter(role=role).select_related("user", "user__staff_profile").order_by("pk"):
        if not ur.user.is_active or ur.user_id in seen:
            continue
        seen.add(ur.user_id)
        sp = getattr(ur.user, "staff_profile", None)
        if sp is not None:
            yield sp


def _resolve_pc_from_candidates(
    candidates,
    *,
    spec: str,
    unit_label: str,
) -> User | None:
    """Pick PC from branch-scoped candidates: specialization, then unit, then first candidate."""
    user_list = list(candidates)
    if not user_list:
        return None

    if spec:
        for user in user_list:
            sp = getattr(user, "staff_profile", None)
            if sp and _specialization_matches(sp.specialization, spec):
                return user

    if unit_label:
        for user in user_list:
            sp = getattr(user, "staff_profile", None)
            if not sp:
                continue
            if (sp.specialization or "").strip():
                continue
            if sp.unit and _unit_labels_match(unit_label, sp.unit):
                return user

    return user_list[0]


def _scope_record_for_resolution(
    req: ExamModerationRequest | None,
    *,
    branch: str = "",
    unit: str = "",
    specialization: str = "",
    course_code: str = "",
    source_course: Course | None = None,
    owner: User | None = None,
):
    if req is not None:
        return req
    branch = (branch or "").strip()
    if not branch:
        return None
    return SimpleNamespace(
        branch=branch,
        unit=(unit or "").strip(),
        specialization=(specialization or "").strip(),
        course_code=(course_code or "").strip(),
        source_course=source_course,
        source_cdp=None,
        created_by=owner,
        owner=owner,
    )


def _extract_resolution_fields(
    req: ExamModerationRequest | None,
    *,
    specialization: str = "",
    unit: str = "",
    source_course: Course | None = None,
    course_code: str = "",
    branch: str = "",
) -> tuple[str, str, str, Course | None]:
    spec = (specialization or "").strip()
    unit_label = (unit or "").strip()
    course = source_course

    if req is not None:
        spec = spec or (req.specialization or "").strip()
        unit_label = unit_label or (req.unit or "").strip()
        branch = branch or (req.branch or "").strip()
        if course is None and req.source_course_id:
            course = req.source_course
        if course is None and (req.course_code or "").strip():
            course = Course.objects.filter(code=(req.course_code or "").strip()).first()

    if course is not None:
        spec = spec or (course.specialization or "").strip()
        unit_label = unit_label or (course.unit or "").strip()
        if not branch:
            branch = (getattr(course, "branch", None) or "").strip()
    elif (course_code or "").strip() and not spec:
        course = Course.objects.filter(code=(course_code or "").strip()).first()
        if course is not None:
            spec = (course.specialization or "").strip()
            unit_label = unit_label or (course.unit or "").strip()
            if not branch:
                branch = (getattr(course, "branch", None) or "").strip()

    return spec, unit_label, branch, course


def _resolve_program_coordinator_core(
    scope_record,
    *,
    spec: str,
    unit_label: str,
) -> User | None:
    if scope_record is not None:
        scope = extract_record_scope(scope_record)
        if scope.scope_ok:
            candidates = program_coordinator_candidates_for_record(scope_record)
            pc = _resolve_pc_from_candidates(candidates, spec=spec, unit_label=unit_label)
            if pc is not None:
                return pc
            return None

    if spec:
        for sp in _iter_program_coordinator_profiles():
            if _specialization_matches(sp.specialization, spec):
                return sp.user

    if unit_label:
        for sp in _iter_program_coordinator_profiles():
            if (sp.specialization or "").strip():
                continue
            if sp.unit and _unit_labels_match(unit_label, sp.unit):
                return sp.user

    return get_first_user_for_role_key("PROGRAM_COORDINATOR")


def exam_moderation_pc_resolution_blocked_message(
    *,
    initiator: User | None,
    resolved: User | None,
    req: ExamModerationRequest | None = None,
    specialization: str = "",
    unit: str = "",
    source_course: Course | None = None,
    course_code: str = "",
    branch: str = "",
) -> str | None:
    """Return setup message when scoped PC initiator requires Deputy but none resolved."""
    if not initiator or resolved is not None:
        return None
    spec, unit_label, branch, course = _extract_resolution_fields(
        req,
        specialization=specialization,
        unit=unit,
        source_course=source_course,
        course_code=course_code,
        branch=branch,
    )
    scope_record = _scope_record_for_resolution(
        req,
        branch=branch,
        unit=unit_label,
        specialization=spec,
        course_code=course_code or (req.course_code if req else ""),
        source_course=course,
        owner=initiator,
    )
    if scope_record is None:
        return None
    if pc_stage_requires_deputy_assignee(scope_record, initiator):
        return EM_NO_DEPUTY_PC_MESSAGE
    return None


def pc_resolution_audit_role(user: User | None) -> str | None:
    if not user:
        return None
    return selected_role_for_pc_stage_user(user)


def resolve_program_coordinator_for_exam_moderation(
    req: ExamModerationRequest | None = None,
    *,
    specialization: str = "",
    unit: str = "",
    source_course: Course | None = None,
    course_code: str = "",
    branch: str = "",
    initiator: User | None = None,
) -> User | None:
    """
    Return the PC-stage assignee for exam moderation.

    Normal initiator: scoped Program Coordinator (specialization/unit rules).
    Scoped PC initiator: scoped Deputy Program Coordinator (owner excluded).
    """
    spec, unit_label, branch, course = _extract_resolution_fields(
        req,
        specialization=specialization,
        unit=unit,
        source_course=source_course,
        course_code=course_code,
        branch=branch,
    )

    owner = initiator
    if owner is None and req is not None:
        owner = getattr(req, "owner", None) or getattr(req, "created_by", None)

    scope_record = _scope_record_for_resolution(
        req,
        branch=branch,
        unit=unit_label,
        specialization=spec,
        course_code=course_code or (req.course_code if req else ""),
        source_course=course,
        owner=owner,
    )

    if scope_record is not None and owner and pc_stage_requires_deputy_assignee(scope_record, owner):
        candidates = pc_stage_candidates_for_submit(scope_record, owner)
        return _resolve_pc_from_candidates(candidates, spec=spec, unit_label=unit_label)

    return _resolve_program_coordinator_core(scope_record, spec=spec, unit_label=unit_label)


def sync_program_coordinator_for_request(req: ExamModerationRequest) -> bool:
    """Re-resolve PC from course data; persist when changed. Skips delegated Deputy PC assignees."""
    if req.program_coordinator_id:
        assignee = req.program_coordinator
        if assignee is None or assignee.pk != req.program_coordinator_id:
            assignee = User.objects.filter(pk=req.program_coordinator_id).first()
        if assignee and user_is_deputy_pc(assignee):
            return False

    pc = resolve_program_coordinator_for_exam_moderation(req, initiator=req.owner)
    if pc is None or req.program_coordinator_id == pc.id:
        return False
    req.program_coordinator = pc
    req.save(update_fields=["program_coordinator", "updated_at"])
    return True
