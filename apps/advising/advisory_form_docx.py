"""
DOCX export for advisor-signed official advising forms (W3B).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from apps.artifacts.models import Artifact
from apps.cdp_builder.docx_template_engine import fill_docx_template, get_template_path

from .action_services import _log_action_event
from .advisory_audit_docx import artifact_file_bytes
from .advisory_form_registry import (
    form_key_for_action,
    get_form_definition,
    is_official_form_action,
)
from .models import AdvisingAction, AdvisingActionAuditLog, AdvisingActionGeneratedDocument

ADVISORY_FORM_TEMPLATES_DIR = "media/advising_templates"
ARTIFACT_TYPE_OFFICIAL_FORM_DOCX = "ADVISING_ACTION_OFFICIAL_FORM_DOCX"
ARTIFACT_TYPE_OFFICIAL_FORM_DOCX_FINAL = "ADVISING_ACTION_OFFICIAL_FORM_DOCX_FINAL"

CHECKBOX_CHECKED = "☑"
CHECKBOX_UNCHECKED = "☐"

USER_FACING_TEMPLATE_UNAVAILABLE = (
    "Official advising form template is not available yet. Please contact the system administrator."
)

_DATE_KEY_SUFFIXES = ("_date",)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class AdvisoryFormDocxError(Exception):
    """Raised when an official advising form DOCX cannot be generated."""

    def __init__(self, *, user_message: str, detail: str = ""):
        self.user_message = user_message
        self.detail = detail
        super().__init__(detail or user_message)


def is_advisory_form_docx_eligible(action: AdvisingAction) -> bool:
    if not is_official_form_action(action):
        return False
    return action.advisor_signed_at is not None


def get_advisory_form_template_path(action: AdvisingAction) -> Path:
    form_key = form_key_for_action(action)
    if not form_key:
        raise AdvisoryFormDocxError(
            user_message="This action is not an official advising form.",
            detail=f"Unknown action type: {action.action_type}",
        )
    definition = get_form_definition(form_key)
    relative = f"{ADVISORY_FORM_TEMPLATES_DIR}/{definition['docx_filename']}"
    return get_template_path(relative, settings.BASE_DIR)


def ensure_advisory_form_template_ready(action: AdvisingAction) -> Path:
    path = get_advisory_form_template_path(action)
    if not path.is_file():
        raise AdvisoryFormDocxError(
            user_message=USER_FACING_TEMPLATE_UNAVAILABLE,
            detail=f"Template not found: {path}",
        )
    if path.suffix.lower() != ".docx":
        raise AdvisoryFormDocxError(
            user_message=USER_FACING_TEMPLATE_UNAVAILABLE,
            detail=f"Template is not a .docx file: {path}",
        )
    try:
        from docx import Document

        Document(str(path))
    except Exception as exc:
        raise AdvisoryFormDocxError(
            user_message=USER_FACING_TEMPLATE_UNAVAILABLE,
            detail=f"Template unreadable: {path} ({exc})",
        ) from exc
    return path


def _coerce_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if value in (None, "", "false", "False", "0", 0):
        return False
    return bool(value)


def _format_checkbox(value) -> str:
    return CHECKBOX_CHECKED if _coerce_bool(value) else CHECKBOX_UNCHECKED


def _looks_like_date_key(key: str) -> bool:
    return key.endswith(_DATE_KEY_SUFFIXES) or key in {"form_date", "advising_date", "next_advising_session_date"}


def _format_text_value(key: str, value) -> str:
    if value is None or value is False:
        return ""
    if value is True:
        return ""
    if isinstance(value, datetime):
        return timezone.localtime(value).strftime("%d %B %Y")
    if isinstance(value, date):
        return value.strftime("%d %B %Y")
    text = str(value).strip()
    if _looks_like_date_key(key) and _ISO_DATE_RE.match(text):
        try:
            return datetime.strptime(text, "%Y-%m-%d").date().strftime("%d %B %Y")
        except ValueError:
            pass
    return text


def _all_docx_context_keys(form_key: str) -> tuple[str, ...]:
    definition = get_form_definition(form_key)
    return definition["text_fields"] + definition["checkbox_keys"] + (
        "advisor_signature_date",
        "student_signature_date",
    )


def build_advisory_form_docx_context(action: AdvisingAction) -> dict[str, str]:
    form_key = form_key_for_action(action)
    if not form_key:
        raise AdvisoryFormDocxError(
            user_message="This action is not an official advising form.",
            detail=f"Unknown action type: {action.action_type}",
        )
    payload = dict(action.structured_payload_json or {})
    definition = get_form_definition(form_key)
    context: dict[str, str] = {}

    for field in definition["text_fields"]:
        context[field] = _format_text_value(field, payload.get(field, ""))

    for key in definition["checkbox_keys"]:
        context[key] = _format_checkbox(payload.get(key))

    if action.advisor_signed_at:
        context["advisor_signature_date"] = timezone.localtime(action.advisor_signed_at).strftime("%d %B %Y")
    else:
        context["advisor_signature_date"] = ""
    if action.student_signed_at:
        context["student_signature_date"] = timezone.localtime(action.student_signed_at).strftime("%d %B %Y")
    else:
        context["student_signature_date"] = ""

    for key in _all_docx_context_keys(form_key):
        context.setdefault(key, "")

    return context


def build_advisory_form_docx_images(action: AdvisingAction) -> dict[str, bytes]:
    images: dict[str, bytes] = {}
    if action.advisor_signature_artifact_id:
        data = artifact_file_bytes(action.advisor_signature_artifact)
        if data:
            images["advisor_signature"] = data
    if action.student_signature_artifact_id:
        data = artifact_file_bytes(action.student_signature_artifact)
        if data:
            images["student_signature"] = data
    return images


def _existing_official_form_docx(action: AdvisingAction) -> AdvisingActionGeneratedDocument | None:
    if not action.form_template_key:
        return None
    return (
        AdvisingActionGeneratedDocument.objects.filter(
            action=action,
            kind=AdvisingActionGeneratedDocument.KIND_OFFICIAL_FORM_DOCX,
            template_key=action.form_template_key,
        )
        .select_related("artifact")
        .order_by("-generated_at", "-id")
        .first()
    )


def build_advisory_form_docx_filename(action: AdvisingAction) -> str:
    student_id = (action.student.student_id or "student").replace(" ", "_")
    template_key = action.form_template_key or "official_form"
    return f"{template_key}_{action.pk}_{student_id}.docx"


def build_advisory_form_docx_bytes(action: AdvisingAction) -> bytes:
    template_path = ensure_advisory_form_template_ready(action)
    context = build_advisory_form_docx_context(action)
    images = build_advisory_form_docx_images(action)
    return fill_docx_template(template_path, context, images=images or None)


@transaction.atomic
def generate_advisory_form_docx(*, action: AdvisingAction, actor) -> AdvisingActionGeneratedDocument:
    AdvisingAction.objects.select_for_update().get(pk=action.pk)
    action = (
        AdvisingAction.objects.select_related("student", "advisor_signature_artifact")
        .get(pk=action.pk)
    )
    if not is_advisory_form_docx_eligible(action):
        raise AdvisoryFormDocxError(
            user_message="Generate the DOCX after the advisor has signed this form.",
            detail=f"Action {action.pk} status={action.status} advisor_signed_at={action.advisor_signed_at}",
        )

    existing = _existing_official_form_docx(action)
    if existing:
        return existing

    docx_bytes = build_advisory_form_docx_bytes(action)
    filename = build_advisory_form_docx_filename(action)
    artifact = Artifact.objects.create(
        artifact_type=ARTIFACT_TYPE_OFFICIAL_FORM_DOCX,
        uploaded_by=actor,
        file=ContentFile(docx_bytes, name=filename),
        original_name=filename,
        metadata={
            "action_id": action.pk,
            "action_type": action.action_type,
            "form_template_key": action.form_template_key,
            "student_id": action.student.student_id,
        },
    )
    document = AdvisingActionGeneratedDocument.objects.create(
        action=action,
        artifact=artifact,
        kind=AdvisingActionGeneratedDocument.KIND_OFFICIAL_FORM_DOCX,
        template_key=action.form_template_key,
        generated_by=actor,
    )
    _log_action_event(
        action=action,
        actor=actor,
        event_type=AdvisingActionAuditLog.ACTION_DOCUMENT_GENERATED,
        new_value={
            "generated_document_id": document.pk,
            "artifact_id": artifact.pk,
            "form_template_key": action.form_template_key,
            "action_id": action.pk,
            "action_type": action.action_type,
        },
    )
    return document


def get_existing_official_form_docx(action: AdvisingAction) -> AdvisingActionGeneratedDocument | None:
    """Return the stored official form DOCX for this action, if any."""
    return _existing_official_form_docx(action)


def _existing_final_official_form_docx(action: AdvisingAction) -> AdvisingActionGeneratedDocument | None:
    if not action.form_template_key:
        return None
    return (
        AdvisingActionGeneratedDocument.objects.filter(
            action=action,
            kind=AdvisingActionGeneratedDocument.KIND_OFFICIAL_FORM_DOCX_FINAL,
            template_key=action.form_template_key,
        )
        .select_related("artifact")
        .order_by("-generated_at", "-id")
        .first()
    )


def build_final_advisory_form_docx_filename(action: AdvisingAction) -> str:
    student_id = (action.student.student_id or "student").replace(" ", "_")
    template_key = action.form_template_key or "official_form"
    return f"{template_key}_{action.pk}_{student_id}_final.docx"


def is_final_advisory_form_docx_eligible(action: AdvisingAction) -> bool:
    if not is_official_form_action(action):
        return False
    return action.student_signed_at is not None and action.student_signature_artifact_id is not None


@transaction.atomic
def generate_final_advisory_form_docx(*, action: AdvisingAction, actor) -> AdvisingActionGeneratedDocument:
    AdvisingAction.objects.select_for_update().get(pk=action.pk)
    action = (
        AdvisingAction.objects.select_related(
            "student",
            "advisor_signature_artifact",
            "student_signature_artifact",
        )
        .get(pk=action.pk)
    )
    if not is_final_advisory_form_docx_eligible(action):
        raise AdvisoryFormDocxError(
            user_message="Generate the final DOCX after the student has signed this form.",
            detail=f"Action {action.pk} student_signed_at={action.student_signed_at}",
        )

    existing = _existing_final_official_form_docx(action)
    if existing:
        return existing

    docx_bytes = build_advisory_form_docx_bytes(action)
    filename = build_final_advisory_form_docx_filename(action)
    artifact = Artifact.objects.create(
        artifact_type=ARTIFACT_TYPE_OFFICIAL_FORM_DOCX_FINAL,
        uploaded_by=actor,
        file=ContentFile(docx_bytes, name=filename),
        original_name=filename,
        metadata={
            "action_id": action.pk,
            "action_type": action.action_type,
            "form_template_key": action.form_template_key,
            "student_id": action.student.student_id,
            "student_signed": True,
        },
    )
    document = AdvisingActionGeneratedDocument.objects.create(
        action=action,
        artifact=artifact,
        kind=AdvisingActionGeneratedDocument.KIND_OFFICIAL_FORM_DOCX_FINAL,
        template_key=action.form_template_key,
        generated_by=actor,
    )
    _log_action_event(
        action=action,
        actor=actor,
        event_type=AdvisingActionAuditLog.ACTION_DOCUMENT_GENERATED,
        new_value={
            "generated_document_id": document.pk,
            "artifact_id": artifact.pk,
            "form_template_key": action.form_template_key,
            "action_id": action.pk,
            "action_type": action.action_type,
            "student_signed": True,
            "document_kind": AdvisingActionGeneratedDocument.KIND_OFFICIAL_FORM_DOCX_FINAL,
        },
    )
    return document


def get_existing_final_official_form_docx(action: AdvisingAction) -> AdvisingActionGeneratedDocument | None:
    """Return the stored final official form DOCX for this action, if any."""
    return _existing_final_official_form_docx(action)
