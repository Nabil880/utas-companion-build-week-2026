from __future__ import annotations

from copy import deepcopy

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.utils import timezone

from apps.artifacts.models import Artifact
from apps.workflows.models import AuditLog

from .ai_services import mark_student_ai_outputs_stale
from .action_registry import get_action_template
from .evaluation_persistence import get_latest_evaluation_run, is_evaluation_stale, evaluate_student_profile
from .models import (
    AdvisingAction,
    AdvisingActionAttachment,
    AdvisingActionAuditLog,
    AdvisingActionCourse,
    AdvisingActionGeneratedDocument,
    AdvisingActionStatusLog,
    AdvisingStudentProfile,
)


def _serialize_action(action: AdvisingAction) -> dict:
    return {
        "id": action.pk,
        "action_type": action.action_type,
        "status": action.status,
        "title": action.title,
        "summary": action.summary,
        "student_reason": action.student_reason,
        "advisor_remarks": action.advisor_remarks,
        "concerns_discussed": action.concerns_discussed,
        "agreed_actions": action.agreed_actions,
        "undertaking_reason": action.undertaking_reason,
        "undertaking_trigger": action.undertaking_trigger,
        "escalation_reason": action.escalation_reason,
        "recommended_decision": action.recommended_decision,
        "notes": action.notes,
        "next_step": action.next_step,
        "meeting_date": str(action.meeting_date) if action.meeting_date else "",
        "meeting_mode": action.meeting_mode,
        "follow_up_date": str(action.follow_up_date) if action.follow_up_date else "",
        "due_date": str(action.due_date) if action.due_date else "",
        "assigned_to_id": action.assigned_to_id,
        "escalated_to": action.escalated_to,
        "urgency": action.urgency,
        "typed_student_name": action.typed_student_name,
        "typed_advisor_name": action.typed_advisor_name,
        "acknowledgment_checked": action.acknowledgment_checked,
        "requires_rule_snapshot": action.requires_rule_snapshot,
        "rule_snapshot_json": deepcopy(action.rule_snapshot_json or {}),
        "structured_payload_json": deepcopy(action.structured_payload_json or {}),
    }


_ADVISING_LOCAL_TO_CENTRAL_ACTION = {
    AdvisingActionAuditLog.ACTION_CREATED: "ADVISING_ACTION_CREATED",
    AdvisingActionAuditLog.ACTION_UPDATED: "ADVISING_ACTION_UPDATED",
    AdvisingActionAuditLog.ACTION_STATUS_CHANGED: "ADVISING_ACTION_STATUS_CHANGED",
    AdvisingActionAuditLog.ACTION_ATTACHMENT_ADDED: "ADVISING_ACTION_ATTACHMENT_ADDED",
    AdvisingActionAuditLog.ACTION_DOCUMENT_GENERATED: "ADVISING_ACTION_DOCUMENT_GENERATED",
    AdvisingActionAuditLog.ACTION_ADVISOR_SIGNED: "ADVISING_ACTION_ADVISOR_SIGNED",
    AdvisingActionAuditLog.ACTION_PUBLIC_LINK_CREATED: "ADVISING_ACTION_PUBLIC_LINK_CREATED",
    AdvisingActionAuditLog.ACTION_PUBLIC_LINK_REVOKED: "ADVISING_ACTION_PUBLIC_LINK_REVOKED",
    AdvisingActionAuditLog.ACTION_STUDENT_SIGNED: "ADVISING_ACTION_STUDENT_SIGNED",
}


def _advising_action_course_codes_list(action: AdvisingAction) -> list[str]:
    return sorted(action.linked_courses.values_list("course__code", flat=True))


def _advising_action_central_base(action: AdvisingAction) -> dict:
    return {
        "status": action.status,
        "action_type": action.action_type,
        "student_id": action.student.student_id,
        "course_codes": _advising_action_course_codes_list(action),
    }


def _log_action_event(*, action: AdvisingAction, actor, event_type: str, old_value=None, new_value=None, note: str = ""):
    AdvisingActionAuditLog.objects.create(
        action=action,
        actor=actor,
        event_type=event_type,
        old_value=old_value or {},
        new_value=new_value or {},
        note=note,
    )
    central_action = _ADVISING_LOCAL_TO_CENTRAL_ACTION.get(event_type)
    if not central_action:
        return

    action.refresh_from_db()
    old_value = old_value or {}
    new_value = new_value or {}

    before = None
    after: dict

    if event_type == AdvisingActionAuditLog.ACTION_CREATED:
        after = _advising_action_central_base(action)
    elif event_type == AdvisingActionAuditLog.ACTION_UPDATED:
        before = {
            "status": old_value.get("status"),
            "action_type": old_value.get("action_type"),
        }
        after = _advising_action_central_base(action)
    elif event_type == AdvisingActionAuditLog.ACTION_STATUS_CHANGED:
        codes = _advising_action_course_codes_list(action)
        before = {**old_value, "course_codes": codes}
        after = {
            **new_value,
            "action_type": action.action_type,
            "student_id": action.student.student_id,
            "course_codes": codes,
        }
    elif event_type == AdvisingActionAuditLog.ACTION_ATTACHMENT_ADDED:
        after = {
            **_advising_action_central_base(action),
            "attachment_id": new_value.get("attachment_id"),
            "artifact_id": new_value.get("artifact_id"),
            "label": (str(new_value.get("label") or "")[:200]),
        }
    elif event_type == AdvisingActionAuditLog.ACTION_DOCUMENT_GENERATED:
        after = {
            **_advising_action_central_base(action),
            "action_id": action.pk,
            "form_template_key": new_value.get("form_template_key") or action.form_template_key or "",
            "generated_document_id": new_value.get("generated_document_id"),
            "artifact_id": new_value.get("artifact_id"),
            "student_signed": bool(new_value.get("student_signed")),
            "document_kind": new_value.get("document_kind") or "",
        }
    elif event_type == AdvisingActionAuditLog.ACTION_ADVISOR_SIGNED:
        after = {
            "action_id": action.pk,
            "action_type": action.action_type,
            "form_template_key": action.form_template_key,
            "student_id": action.student.student_id,
            "advisor_id": action.owner_id,
            "status": action.status,
            "advisor_signed_at": new_value.get("advisor_signed_at"),
        }
    elif event_type == AdvisingActionAuditLog.ACTION_PUBLIC_LINK_CREATED:
        after = {
            "action_id": action.pk,
            "action_type": action.action_type,
            "form_template_key": action.form_template_key,
            "token_id": new_value.get("token_id"),
            "expires_at": new_value.get("expires_at"),
        }
    elif event_type == AdvisingActionAuditLog.ACTION_PUBLIC_LINK_REVOKED:
        after = {
            "action_id": action.pk,
            "token_id": new_value.get("token_id"),
        }
    elif event_type == AdvisingActionAuditLog.ACTION_STUDENT_SIGNED:
        after = {
            "action_id": action.pk,
            "action_type": action.action_type,
            "student_id": action.student.student_id,
            "student_signed_at": new_value.get("student_signed_at"),
            "signed_via": new_value.get("signed_via") or "public_link",
            "token_id": new_value.get("token_id"),
        }
    else:
        return

    AuditLog.objects.create(
        actor=actor,
        action=central_action,
        entity_type="AdvisingAction",
        entity_id=str(action.pk),
        before=before,
        after=after,
    )


def _ensure_evaluation(student: AdvisingStudentProfile):
    run = get_latest_evaluation_run(student=student)
    if run is None or is_evaluation_stale(student=student):
        run, _ = evaluate_student_profile(student=student, persist=True)
    return run


def build_action_rule_snapshot(*, student: AdvisingStudentProfile, action_type: str) -> dict:
    run = _ensure_evaluation(student)
    if not run:
        return {}
    relevant_codes = {
        AdvisingAction.TYPE_WITHDRAWAL: {"withdrawal_allowance", "probation_undertaking", "study_duration"},
        AdvisingAction.TYPE_POSTPONEMENT: {"postponement_allowance", "study_duration", "probation_undertaking"},
        AdvisingAction.TYPE_UNDERTAKING: {"probation_undertaking", "repeat_improve"},
        AdvisingAction.TYPE_ESCALATION: {"progression_eligibility", "level_mixing", "english_requirement", "study_duration"},
    }.get(action_type, set())
    payload = {
        "evaluation_run_id": run.pk,
        "overall_status": run.overall_status,
        "evaluated_at": run.evaluated_at.isoformat(),
        "items": [],
    }
    for item in run.items.all():
        if relevant_codes and item.rule_code not in relevant_codes:
            continue
        payload["items"].append(
            {
                "rule_code": item.rule_code,
                "rule_label": item.rule_label,
                "status": item.status,
                "short_reason": item.short_reason,
                "detailed_reason": item.detailed_reason,
                "recommendation": item.recommendation,
                "needs_registrar_review": item.needs_registrar_review,
            }
        )
    return payload


@transaction.atomic
def create_or_update_action(*, student: AdvisingStudentProfile, actor, cleaned_data: dict, action: AdvisingAction | None = None):
    template = get_action_template(cleaned_data["action_type"] if action is None else action.action_type)
    if action is not None and action.student_id != student.id:
        raise ValueError("Advising actions cannot be reassigned to a different student.")
    old_value = _serialize_action(action) if action else {}
    if action is None:
        action = AdvisingAction(
            student=student,
            owner=student.advisor or actor,
            created_by=actor,
            action_type=cleaned_data["action_type"],
        )
        event_type = AdvisingActionAuditLog.ACTION_CREATED
    else:
        event_type = AdvisingActionAuditLog.ACTION_UPDATED

    action.title = cleaned_data.get("title") or template["default_title"]
    action.summary = cleaned_data.get("summary", "")
    action.student_reason = cleaned_data.get("student_reason", "")
    action.advisor_remarks = cleaned_data.get("advisor_remarks", "")
    action.concerns_discussed = cleaned_data.get("concerns_discussed", "")
    action.agreed_actions = cleaned_data.get("agreed_actions", "")
    action.undertaking_reason = cleaned_data.get("undertaking_reason", "")
    action.undertaking_trigger = cleaned_data.get("undertaking_trigger", "")
    action.escalation_reason = cleaned_data.get("escalation_reason", "")
    action.recommended_decision = cleaned_data.get("recommended_decision", "")
    action.notes = cleaned_data.get("notes", "")
    action.next_step = cleaned_data.get("next_step", "")
    action.meeting_date = cleaned_data.get("meeting_date")
    action.meeting_mode = cleaned_data.get("meeting_mode", "")
    action.follow_up_date = cleaned_data.get("follow_up_date")
    action.due_date = cleaned_data.get("due_date")
    action.assigned_to = cleaned_data.get("assigned_to")
    action.escalated_to = cleaned_data.get("escalated_to", "")
    action.urgency = cleaned_data.get("urgency") or AdvisingAction.URGENCY_MEDIUM
    action.typed_student_name = cleaned_data.get("typed_student_name", "")
    action.typed_advisor_name = cleaned_data.get("typed_advisor_name", "")
    action.acknowledgment_checked = bool(cleaned_data.get("acknowledgment_checked"))
    action.requires_rule_snapshot = template["requires_rule_snapshot"]
    action.structured_payload_json = cleaned_data.get("structured_payload_json", {})
    if template["requires_rule_snapshot"] or cleaned_data.get("include_rule_snapshot"):
        action.rule_snapshot_json = build_action_rule_snapshot(student=student, action_type=action.action_type)
        action.latest_evaluation_run = _ensure_evaluation(student)
    action.save()

    selected_courses = cleaned_data.get("courses") or []
    if any(course.pk is None for course in selected_courses):
        raise ValueError("Linked advising action courses must exist in the course catalog.")
    action.linked_courses.exclude(course__in=selected_courses).delete()
    existing_ids = set(action.linked_courses.values_list("course_id", flat=True))
    for course in selected_courses:
        if course.pk not in existing_ids:
            AdvisingActionCourse.objects.create(action=action, course=course)

    _log_action_event(
        action=action,
        actor=actor,
        event_type=event_type,
        old_value=old_value,
        new_value=_serialize_action(action),
        note=cleaned_data.get("notes", ""),
    )
    mark_student_ai_outputs_stale(student=student)
    return action


@transaction.atomic
def change_action_status(*, action: AdvisingAction, actor, status: str, note: str = ""):
    old_value = {"status": action.status, "latest_status_note": action.latest_status_note}
    action.status = status
    action.latest_status_note = note
    action.latest_status_changed_at = timezone.now()
    action.latest_status_changed_by = actor
    action.save(update_fields=["status", "latest_status_note", "latest_status_changed_at", "latest_status_changed_by", "updated_at"])
    AdvisingActionStatusLog.objects.create(action=action, status=status, changed_by=actor, status_note=note)
    _log_action_event(
        action=action,
        actor=actor,
        event_type=AdvisingActionAuditLog.ACTION_STATUS_CHANGED,
        old_value=old_value,
        new_value={"status": status, "latest_status_note": note},
        note=note,
    )
    mark_student_ai_outputs_stale(student=action.student)
    return action


@transaction.atomic
def attach_uploaded_file(*, action: AdvisingAction, actor, uploaded_file, label: str = ""):
    artifact = Artifact.objects.create(
        artifact_type="ADVISING_ACTION_ATTACHMENT",
        uploaded_by=actor,
        file=uploaded_file,
        original_name=getattr(uploaded_file, "name", ""),
        metadata={"action_id": action.pk},
    )
    attachment = AdvisingActionAttachment.objects.create(
        action=action,
        artifact=artifact,
        uploaded_by=actor,
        label=label or artifact.original_name,
        file_type=getattr(uploaded_file, "content_type", ""),
    )
    _log_action_event(
        action=action,
        actor=actor,
        event_type=AdvisingActionAuditLog.ACTION_ATTACHMENT_ADDED,
        new_value={"attachment_id": attachment.pk, "artifact_id": artifact.pk, "label": attachment.label},
    )
    return attachment


def build_action_document_context(action: AdvisingAction) -> dict:
    student = action.student
    advisor = action.owner
    return {
        "action": action,
        "student": student,
        "advisor": advisor,
        "courses": [link.course for link in action.linked_courses.select_related("course")],
        "rule_snapshot": action.rule_snapshot_json or {},
        "generated_at": timezone.localtime(),
    }


@transaction.atomic
def generate_action_record_document(*, action: AdvisingAction, actor):
    template = get_action_template(action.action_type)
    html = render_to_string(template["document_template"], build_action_document_context(action))
    filename = f"advising_action_{action.pk}_{action.action_type.lower()}.html"
    artifact = Artifact.objects.create(
        artifact_type="ADVISING_ACTION_RECORD_HTML",
        uploaded_by=actor,
        file=ContentFile(html.encode("utf-8"), name=filename),
        original_name=filename,
        metadata={"action_id": action.pk, "action_type": action.action_type},
    )
    document = AdvisingActionGeneratedDocument.objects.create(
        action=action,
        artifact=artifact,
        kind=AdvisingActionGeneratedDocument.KIND_RECORD,
        template_key=template["document_template"],
        generated_by=actor,
    )
    _log_action_event(
        action=action,
        actor=actor,
        event_type=AdvisingActionAuditLog.ACTION_DOCUMENT_GENERATED,
        new_value={"generated_document_id": document.pk, "artifact_id": artifact.pk},
    )
    return document


def get_student_actions(*, student: AdvisingStudentProfile):
    return student.actions.select_related(
        "owner",
        "created_by",
        "latest_status_changed_by",
        "assigned_to",
        "latest_evaluation_run",
    ).prefetch_related(
        "linked_courses__course",
        "attachments__artifact",
        "generated_documents__artifact",
        "status_logs__changed_by",
        "audit_logs__actor",
    )


def get_actions_dashboard_queryset(*, user):
    qs = AdvisingAction.objects.select_related(
        "student",
        "owner",
        "created_by",
        "assigned_to",
    ).prefetch_related("linked_courses__course")
    if user.is_superuser:
        return qs
    return qs.filter(
        Q(owner=user)
        | Q(student__advisor=user)
        | Q(escalated_to__icontains=user.get_full_name() or user.username)
    ).distinct()
