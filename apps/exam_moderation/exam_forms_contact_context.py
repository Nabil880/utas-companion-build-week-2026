"""Resolve active exam invigilation contact settings for exam forms export (INV-R2C)."""

from __future__ import annotations

from dataclasses import dataclass

from apps.accounts.committee_branch_scope import normalize_branch_value
from apps.exams_invigilation.contact_settings import get_active_exam_contact_setting
from apps.exams_invigilation.models import ExamInvigilationContactSetting
from apps.final_year_projects.org import units_equivalent

from .exam_forms_staff import resolve_exam_forms_branch
from .models import ExamModerationExamFormsExport, ExamModerationRequest


@dataclass(frozen=True)
class ExamFormsContactScope:
    branch: str
    unit: str
    department: str = ""
    unit_candidates: tuple[str, ...] = ()
    department_candidates: tuple[str, ...] = ()


def _dedupe_nonempty(values: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in values:
        value = (raw or "").strip()
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(value)
    return ordered


def resolve_exam_forms_contact_scope(
    req: ExamModerationRequest,
    *,
    export: ExamModerationExamFormsExport | None = None,
) -> ExamFormsContactScope | None:
    """
    Resolve branch/unit/department for contact-setting lookup from the moderation request only.

    Branch: persisted request.branch snapshot when present; otherwise creator/owner profile
    branch via resolve_exam_forms_branch (same package context, not cross-branch fallback).

    Unit: request.unit, manual export unit, source course/CDP unit, then owner profile unit.
    Candidates are tried in order during lookup; units_equivalent matches labels for the
    same logical unit only (no cross-unit fallback).

    Department: manual export department, source course department, then owner profile
    department. Lookup tries the resolved department first, then blank department within
    the same branch+unit only.
    """
    branch = normalize_branch_value((req.branch or "").strip()) or (req.branch or "").strip()
    if not branch:
        branch = normalize_branch_value(resolve_exam_forms_branch(req)) or resolve_exam_forms_branch(req)
    if not branch:
        return None

    manual = dict((export.manual_fields_json if export else None) or {})
    unit_candidates = _dedupe_nonempty(
        [
            req.unit,
            manual.get("unit"),
            getattr(req.source_course, "unit", "") if req.source_course_id else "",
            getattr(req.source_cdp, "unit", "") if req.source_cdp_id else "",
            getattr(getattr(req.owner, "staff_profile", None), "unit", ""),
        ]
    )
    if not unit_candidates:
        return None

    department_candidates = _dedupe_nonempty(
        [
            manual.get("department"),
            getattr(req.source_course, "department", "") if req.source_course_id else "",
            getattr(getattr(req.owner, "staff_profile", None), "department", ""),
        ]
    )
    department = department_candidates[0] if department_candidates else ""

    return ExamFormsContactScope(
        branch=branch,
        unit=unit_candidates[0],
        department=department,
        unit_candidates=tuple(unit_candidates),
        department_candidates=tuple(department_candidates),
    )


def _department_lookup_order(candidates: list[str]) -> list[str]:
    ordered = _dedupe_nonempty(candidates)
    if "" not in ordered:
        ordered.append("")
    return ordered


def _unit_candidates_for_lookup(
    req: ExamModerationRequest,
    *,
    export: ExamModerationExamFormsExport | None = None,
    scope: ExamFormsContactScope | None = None,
) -> list[str]:
    if scope and scope.unit_candidates:
        return list(scope.unit_candidates)
    manual = dict((export.manual_fields_json if export else None) or {})
    return _dedupe_nonempty(
        [
            req.unit,
            manual.get("unit"),
            getattr(req.source_course, "unit", "") if req.source_course_id else "",
            getattr(req.source_cdp, "unit", "") if req.source_cdp_id else "",
            getattr(getattr(req.owner, "staff_profile", None), "unit", ""),
        ]
    )


def lookup_active_exam_contact_for_request(
    req: ExamModerationRequest,
    contact_type: str,
    *,
    export: ExamModerationExamFormsExport | None = None,
) -> ExamInvigilationContactSetting | None:
    scope = resolve_exam_forms_contact_scope(req, export=export)
    if not scope or not scope.branch:
        return None

    branch = normalize_branch_value(scope.branch) or scope.branch
    unit_candidates = _unit_candidates_for_lookup(req, export=export, scope=scope)
    if not unit_candidates:
        return None

    department_candidates = list(scope.department_candidates) or ([scope.department] if scope.department else [])
    for unit in unit_candidates:
        for dept in _department_lookup_order(department_candidates):
            exact = get_active_exam_contact_setting(branch, unit, dept, contact_type)
            if exact:
                return exact
            for setting in ExamInvigilationContactSetting.objects.filter(
                branch=branch,
                department=(dept or "").strip(),
                contact_type=contact_type,
                is_active=True,
            ):
                if units_equivalent(setting.unit, unit):
                    return setting
    return None


def _phone_from_setting(setting: ExamInvigilationContactSetting | None) -> str:
    if not setting:
        return ""
    return (setting.phone_number or "").strip()


def _label_from_setting(setting: ExamInvigilationContactSetting | None) -> str:
    if not setting:
        return ""
    return (setting.display_label or "").strip()


def build_exam_forms_contact_phone_context(
    req: ExamModerationRequest,
    export: ExamModerationExamFormsExport,
    *,
    manual: dict | None = None,
) -> dict[str, str]:
    manual = dict(manual if manual is not None else (export.manual_fields_json or {}))

    clinic_manual = (manual.get("clinic_phone") or "").strip()
    emergency_manual = (manual.get("college_emergency_phone") or "").strip()

    clinic_setting = lookup_active_exam_contact_for_request(
        req,
        ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
        export=export,
    )
    emergency_setting = lookup_active_exam_contact_for_request(
        req,
        ExamInvigilationContactSetting.CONTACT_TYPE_EMERGENCY,
        export=export,
    )
    exam_office_setting = lookup_active_exam_contact_for_request(
        req,
        ExamInvigilationContactSetting.CONTACT_TYPE_EXAM_OFFICE,
        export=export,
    )

    clinic_phone = clinic_manual or _phone_from_setting(clinic_setting)
    college_emergency_phone = emergency_manual or _phone_from_setting(emergency_setting)
    exam_office_contact_number = _phone_from_setting(exam_office_setting)

    scope_source = clinic_setting or emergency_setting or exam_office_setting
    if scope_source:
        contact_setting_branch = scope_source.branch
        contact_setting_unit = scope_source.unit
        contact_setting_department = scope_source.department
    else:
        resolved = resolve_exam_forms_contact_scope(req, export=export)
        contact_setting_branch = resolved.branch if resolved else ""
        contact_setting_unit = resolved.unit if resolved else ""
        contact_setting_department = resolved.department if resolved else ""

    return {
        "clinic_phone": clinic_phone,
        "college_emergency_phone": college_emergency_phone,
        "exam_coordinator_1_phone": (manual.get("exam_coordinator_1_phone") or "").strip(),
        "exam_coordinator_2_phone": (manual.get("exam_coordinator_2_phone") or "").strip(),
        "clinic_contact_number": clinic_phone,
        "emergency_contact_number": college_emergency_phone,
        "exam_office_contact_number": exam_office_contact_number,
        "clinic_contact_label": _label_from_setting(clinic_setting),
        "emergency_contact_label": _label_from_setting(emergency_setting),
        "exam_office_contact_label": _label_from_setting(exam_office_setting),
        "contact_setting_branch": contact_setting_branch,
        "contact_setting_unit": contact_setting_unit,
        "contact_setting_department": contact_setting_department,
    }
