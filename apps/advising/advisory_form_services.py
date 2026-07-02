"""
Official advising form create / save / advisor-sign services (W3A).
"""

from __future__ import annotations

import re
from copy import deepcopy
from datetime import date, datetime, time
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.artifacts.models import Artifact

from .access import can_manage_action, can_view_student
from .action_services import _log_action_event
from .advisory_form_registry import (
    CHECKBOX_KEYS,
    FORM_DEFINITIONS,
    form_key_for_action,
    get_form_definition,
    is_official_form_action,
)
from .advisory_audit_signoff import signature_file_from_request
from .evaluation_resolvers import AdvisingContextBuilder
from .models import AdvisingAction, AdvisingActionAuditLog, AdvisingStudentProfile

ARTIFACT_TYPE_ADVISOR_SIGNATURE = "ADVISING_ACTION_ADVISOR_SIGNATURE"
PAYLOAD_SCHEMA_VERSION = 1


def _staff_display_name(user) -> str:
    if not user:
        return ""
    full = (user.get_full_name() or "").strip()
    return full or getattr(user, "username", "") or ""


def _decimal_text(value) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _academic_year_from_semester(semester_label: str) -> str:
    text = (semester_label or "").strip()
    match = re.search(r"(20\d{2})", text)
    return match.group(1) if match else ""


def _passed_course_count(context) -> int:
    attempts = getattr(context, "course_attempts", []) or []
    passed = {a.course_code for a in attempts if getattr(a, "passed", False)}
    return len(passed)


def _current_level_course_count(context) -> int:
    level_key = (getattr(context, "current_level_key", None) or "").strip()
    if not level_key:
        return 0
    count = 0
    for plan_course in getattr(context, "curriculum_courses", []) or []:
        if not plan_course.active:
            continue
        bucket = (plan_course.level_bucket or "").strip().upper().replace(" ", "_")
        if bucket.replace("-", "_") == level_key.replace("-", "_") or bucket == level_key:
            count += 1
    return count


def _level_mixing_levels(student, context) -> tuple[str, str]:
    current = student.academic_level or student.level or ""
    if not current:
        current = (getattr(context, "current_level_key", None) or "").replace("_", " ").title()
    target = ""
    try:
        from .evaluation_persistence import get_latest_evaluation_run

        run = get_latest_evaluation_run(student=student)
        if run:
            item = run.items.filter(rule_code="level_mixing").first()
            if item and item.data_used:
                target = (item.data_used.get("target_level") or "").replace("_", " ").title()
    except Exception:
        pass
    return current, target


def build_initial_payload(*, student: AdvisingStudentProfile, actor, form_key: str) -> dict:
    definition = get_form_definition(form_key)
    context = AdvisingContextBuilder().build(student=student)
    current_level, target_level = _level_mixing_levels(student, context)
    semester = student.current_semester_label or (student.source_freshness_json or {}).get("timetable_term_label") or ""
    payload = {
        "schema_version": PAYLOAD_SCHEMA_VERSION,
        "department": student.department or student.transcript_summary_json.get("department") or "Engineering",
        "academic_year": _academic_year_from_semester(semester),
        "semester": semester,
        "advisor_name": _staff_display_name(actor),
        "student_name": student.student_name or "",
        "student_id": student.student_id or "",
        "academic_level": student.academic_level or student.level or "",
        "specialization": student.specialization or "",
        "form_date": date.today().isoformat(),
        "previous_semester_sgpa": _decimal_text(student.semester_gpa),
        "level_cgpa": _decimal_text(student.level_gpa or student.cumulative_gpa),
        "current_level_courses_count": str(_current_level_course_count(context)),
        "courses_passed_count": str(_passed_course_count(context)),
        "allowable_study_period": "",
        "years_completed": "",
        "advising_date": "",
        "start_time": "",
        "end_time": "",
        "advising_notes": "",
        "next_advising_session_date": "",
        "current_level": current_level,
        "target_level": target_level,
        "mixed_courses": "",
        "undertaking_acknowledgment": False,
    }
    for key in CHECKBOX_KEYS:
        payload[key] = False
    if student.is_on_probation or (student.probation_label or "").strip():
        payload["prob"] = True
    for field in definition.get("text_fields", ()):
        payload.setdefault(field, "")
    return payload


def _serialize_form_value(value):
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if value is None:
        return ""
    if isinstance(value, bool):
        return value
    return str(value).strip()


def payload_from_form_cleaned_data(cleaned_data: dict) -> dict:
    payload = {"schema_version": PAYLOAD_SCHEMA_VERSION}
    for key, value in cleaned_data.items():
        if key in CHECKBOX_KEYS or key == "undertaking_acknowledgment":
            payload[key] = bool(value)
        else:
            payload[key] = _serialize_form_value(value)
    for key in CHECKBOX_KEYS:
        payload.setdefault(key, False)
    return payload


def validate_required_payload_fields(*, form_key: str, payload: dict) -> list[str]:
    definition = get_form_definition(form_key)
    missing = []
    for field in definition.get("required_fields", ()):
        value = payload.get(field)
        if value in (None, "", False):
            missing.append(field)
    return missing


def get_official_form_actions(*, student: AdvisingStudentProfile):
    return (
        student.actions.filter(action_type__in=AdvisingAction.OFFICIAL_FORM_TYPES)
        .select_related("advisor_signature_artifact", "owner", "created_by")
        .order_by("-created_at", "-id")
    )


def can_edit_official_form(*, user, action: AdvisingAction) -> bool:
    if not is_official_form_action(action):
        return False
    if action.is_payload_frozen or action.status == AdvisingAction.STATUS_ADVISOR_SIGNED:
        return False
    return can_manage_action(user, action)


@transaction.atomic
def create_draft_form_action(*, student: AdvisingStudentProfile, actor, form_key: str) -> AdvisingAction:
    if not can_view_student(actor, student):
        raise PermissionDenied("You do not have access to this advisee.")
    definition = get_form_definition(form_key)
    payload = build_initial_payload(student=student, actor=actor, form_key=form_key)
    action = AdvisingAction.objects.create(
        student=student,
        owner=student.advisor or actor,
        created_by=actor,
        action_type=definition["action_type"],
        form_template_key=definition["form_template_key"],
        status=AdvisingAction.STATUS_DRAFT,
        title=definition["default_title"],
        typed_student_name=payload.get("student_name", ""),
        typed_advisor_name=payload.get("advisor_name", ""),
        structured_payload_json=payload,
    )
    _log_action_event(
        action=action,
        actor=actor,
        event_type=AdvisingActionAuditLog.ACTION_CREATED,
        new_value={"action_type": action.action_type, "form_template_key": action.form_template_key},
    )
    return action


@transaction.atomic
def save_draft_form_action(*, action: AdvisingAction, actor, form_key: str, cleaned_data: dict) -> AdvisingAction:
    if not can_edit_official_form(user=actor, action=action):
        raise PermissionDenied("This official form cannot be edited.")
    payload = payload_from_form_cleaned_data(cleaned_data)
    old_value = deepcopy(action.structured_payload_json or {})
    action.structured_payload_json = payload
    action.typed_student_name = payload.get("student_name", "")
    action.typed_advisor_name = payload.get("advisor_name", "")
    action.save(
        update_fields=[
            "structured_payload_json",
            "typed_student_name",
            "typed_advisor_name",
            "updated_at",
        ]
    )
    _log_action_event(
        action=action,
        actor=actor,
        event_type=AdvisingActionAuditLog.ACTION_UPDATED,
        old_value=old_value,
        new_value=payload,
    )
    return action


@transaction.atomic
def record_advisor_form_signature(
    *,
    action: AdvisingAction,
    actor,
    form_key: str,
    cleaned_data: dict,
    signature_file,
) -> AdvisingAction:
    if not can_edit_official_form(user=actor, action=action):
        raise PermissionDenied("You cannot sign this official form.")
    if not signature_file:
        raise ValidationError("Draw your signature or upload an image file.")

    payload = payload_from_form_cleaned_data(cleaned_data)
    missing = validate_required_payload_fields(form_key=form_key, payload=payload)
    if missing:
        raise ValidationError(f"Complete required fields before signing: {', '.join(missing)}")

    action = AdvisingAction.objects.select_for_update().get(pk=action.pk)
    if action.is_payload_frozen:
        return action

    sig_artifact = Artifact.objects.create(
        artifact_type=ARTIFACT_TYPE_ADVISOR_SIGNATURE,
        uploaded_by=actor,
        file=signature_file,
        original_name=getattr(signature_file, "name", "signature.png") or "signature.png",
        metadata={
            "action_id": action.pk,
            "student_id": action.student.student_id,
            "form_template_key": action.form_template_key,
        },
    )
    now = timezone.now()
    action.structured_payload_json = payload
    action.typed_student_name = payload.get("student_name", "")
    action.typed_advisor_name = payload.get("advisor_name", "")
    action.advisor_signature_artifact = sig_artifact
    action.advisor_signed_at = now
    action.payload_frozen_at = now
    action.status = AdvisingAction.STATUS_ADVISOR_SIGNED
    action.save(
        update_fields=[
            "structured_payload_json",
            "typed_student_name",
            "typed_advisor_name",
            "advisor_signature_artifact",
            "advisor_signed_at",
            "payload_frozen_at",
            "status",
            "updated_at",
        ]
    )
    _log_action_event(
        action=action,
        actor=actor,
        event_type=AdvisingActionAuditLog.ACTION_ADVISOR_SIGNED,
        new_value={
            "status": action.status,
            "form_template_key": action.form_template_key,
            "advisor_signed_at": action.advisor_signed_at.isoformat(),
        },
    )
    return action


def signature_file_from_advisory_form_request(request):
    return signature_file_from_request(request)
