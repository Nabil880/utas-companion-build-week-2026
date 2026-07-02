"""
Final approved exam package export (EM-SEC-4C / EM-SEC-4E).

Lecturer and Head of Unit each download once within 24 hours of PC approval.
Secure uploads purge automatically after both downloads or when the window expires.
"""

from __future__ import annotations

import io
import zipfile
from datetime import timedelta
from typing import Callable

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import user_effective_role_in
from apps.dashboard.audit_scope import get_allowed_course_codes_for_user

from .exam_paper_pdf import stamp_exam_paper_initials
from .models import ExamModerationRequest, SecureExamPaper
from .moderation_form_docx import generate_moderation_form_docx_bytes
from .package_secret import has_active_secure_uploads
from .paper_access import (
    get_active_secure_paper,
    read_exam_paper_plain_bytes_approved,
    revoke_access_grants_for_request,
)
from .secure_papers import SecurePaperAccessError
from .tos_docx import generate_tos_docx_bytes

FINAL_EXPORT_WINDOW = timedelta(hours=24)

ACTOR_LECTURER = "LECTURER"
ACTOR_HOU = "HOU"

AuditFn = Callable[..., None]

PURGE_REASON_BOTH_DOWNLOADED = "both_downloaded"
PURGE_REASON_EXPIRED_WINDOW = "expired_window"


def _sanitize_filename_part(value: str, *, fallback: str = "unknown") -> str:
    cleaned = "".join(
        c if c.isalnum() or c in "-_" else "_" for c in (value or "").strip()
    )
    return cleaned or fallback


def secure_uploads_purged(req: ExamModerationRequest) -> bool:
    return bool(req.secure_uploads_purged_at)


def request_has_secure_exam_storage(req: ExamModerationRequest) -> bool:
    return SecureExamPaper.objects.filter(moderation_request=req).exists()


def user_is_hou_for_exam_moderation_request(user: User, req: ExamModerationRequest) -> bool:
    """HoU in unit/course scope for this request. No superuser bypass."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return False
    if not has_staff_profile(user):
        return False
    if not user_effective_role_in(user, "HOU"):
        return False
    allowed_codes = get_allowed_course_codes_for_user(user)
    if not allowed_codes:
        return False
    return (req.course_code or "").strip() in allowed_codes


def final_export_actor_type(req: ExamModerationRequest, user: User) -> str | None:
    if req.owner_id == user.id:
        return ACTOR_LECTURER
    if user_is_hou_for_exam_moderation_request(user, req):
        return ACTOR_HOU
    return None


def user_can_download_final_export(req: ExamModerationRequest, user: User) -> bool:
    allowed, _ = check_final_export_download(req, user)
    return allowed


def has_actor_already_downloaded(req: ExamModerationRequest, actor_type: str) -> bool:
    if actor_type == ACTOR_LECTURER:
        return bool(req.final_export_lecturer_downloaded_at)
    if actor_type == ACTOR_HOU:
        return bool(req.final_export_hou_downloaded_at)
    return True


def both_final_export_actors_downloaded(req: ExamModerationRequest) -> bool:
    return bool(req.final_export_lecturer_downloaded_at and req.final_export_hou_downloaded_at)


def _staff_display_name(user) -> str:
    if not user:
        return ""
    profile = getattr(user, "staff_profile", None)
    if profile and getattr(profile, "name", None):
        return (profile.name or "").strip()
    return (user.get_full_name() or user.username or "").strip()


def open_final_export_window(
    req: ExamModerationRequest,
    *,
    actor: User,
    audit_fn: AuditFn,
) -> bool:
    """Set 24-hour export window once when moderation is approved."""
    if req.final_export_available_until:
        return False
    if req.status != "MODERATION_APPROVED":
        return False
    approved_at = req.approved_at or timezone.now()
    req.final_export_available_until = approved_at + FINAL_EXPORT_WINDOW
    req.save(update_fields=["final_export_available_until"])
    audit_fn(
        actor,
        "EXAM_FINAL_EXPORT_AVAILABLE",
        "ExamModerationRequest",
        req.id,
        after={
            "moderation_request_id": req.pk,
            "course_code": req.course_code,
            "course_title": req.course_title,
            "status": req.status,
            "export_available_until": req.final_export_available_until.isoformat(),
            "actor_id": actor.pk,
        },
    )
    return True


def final_export_window_expired(req: ExamModerationRequest, *, now=None) -> bool:
    if not req.final_export_available_until:
        return False
    if secure_uploads_purged(req):
        return False
    now = now or timezone.now()
    return now > req.final_export_available_until


def _record_final_export_expired_audit(
    req: ExamModerationRequest,
    *,
    actor: User | None,
    audit_fn: AuditFn,
) -> None:
    if req.final_export_expired_at:
        return
    now = timezone.now()
    req.final_export_expired_at = now
    req.save(update_fields=["final_export_expired_at"])
    audit_fn(
        actor or req.owner,
        "EXAM_FINAL_EXPORT_EXPIRED",
        "ExamModerationRequest",
        req.id,
        after={
            "moderation_request_id": req.pk,
            "course_code": req.course_code,
            "status": req.status,
            "export_available_until": req.final_export_available_until.isoformat(),
            "expired_at": req.final_export_expired_at.isoformat(),
        },
    )


@transaction.atomic
def purge_secure_uploads_after_final_export(
    req: ExamModerationRequest,
    *,
    actor: User,
    audit_fn: AuditFn,
    reason: str = PURGE_REASON_BOTH_DOWNLOADED,
    included_documents: list[str] | None = None,
    missing_documents: list[dict] | None = None,
) -> dict:
    req = ExamModerationRequest.objects.select_for_update().get(pk=req.pk)
    if req.secure_uploads_purged_at:
        return {"already_purged": True, "purged_count": 0, "secure_paper_ids": []}

    now = timezone.now()
    purged_ids: list[int] = []
    papers = list(
        SecureExamPaper.objects.select_for_update().filter(
            moderation_request=req,
            is_active=True,
        )
    )
    for paper in papers:
        if paper.encrypted_file:
            paper.encrypted_file.delete(save=False)
        paper.encrypted_file = ""
        paper.storage_wrap_nonce = b""
        paper.storage_wrapped_dek = b""
        paper.access_wrap_nonce = None
        paper.access_wrapped_dek = None
        paper.is_active = False
        paper.purged_at = now
        paper.save(
            update_fields=[
                "encrypted_file",
                "storage_wrap_nonce",
                "storage_wrapped_dek",
                "access_wrap_nonce",
                "access_wrapped_dek",
                "is_active",
                "purged_at",
            ]
        )
        purged_ids.append(paper.pk)

    update_fields = ["secure_uploads_purged_at", "secure_uploads_purged_by"]
    if req.exam_paper_artifact_id:
        req.exam_paper_artifact = None
        update_fields.append("exam_paper_artifact")
    if req.exam_paper_version_2_artifact_id:
        req.exam_paper_version_2_artifact = None
        update_fields.append("exam_paper_version_2_artifact")
    if req.supporting_documents_artifact_id:
        req.supporting_documents_artifact = None
        update_fields.append("supporting_documents_artifact")

    req.secure_uploads_purged_at = now
    req.secure_uploads_purged_by = actor
    req.save(update_fields=update_fields)

    revoke_access_grants_for_request(
        req,
        revoked_by=actor,
        reason=f"final_export_purge_{reason}",
    )

    action = (
        "EXAM_SECURE_UPLOADS_PURGED_AFTER_EXPIRY"
        if reason == PURGE_REASON_EXPIRED_WINDOW
        else "EXAM_SECURE_UPLOADS_PURGED_AFTER_EXPORT"
    )
    audit_fn(
        actor,
        action,
        "ExamModerationRequest",
        req.id,
        after={
            "moderation_request_id": req.pk,
            "course_code": req.course_code,
            "status": req.status,
            "purged_reason": reason,
            "purged_file_count": len(purged_ids),
            "secure_paper_ids": purged_ids,
            "actor_id": actor.pk,
            "included_documents": included_documents or [],
            "missing_documents": missing_documents or [],
        },
    )
    return {"already_purged": False, "purged_count": len(purged_ids), "secure_paper_ids": purged_ids}


def purge_if_final_export_window_expired(
    req: ExamModerationRequest,
    *,
    actor: User | None,
    audit_fn: AuditFn,
) -> bool:
    """Lazy auto-purge when the 24-hour window has passed."""
    if secure_uploads_purged(req):
        return False
    if not final_export_window_expired(req):
        return False
    _record_final_export_expired_audit(req, actor=actor, audit_fn=audit_fn)
    purge_secure_uploads_after_final_export(
        req,
        actor=actor or req.owner,
        audit_fn=audit_fn,
        reason=PURGE_REASON_EXPIRED_WINDOW,
    )
    return True


def purge_expired_final_exports(
    *,
    now=None,
    audit_fn: AuditFn,
) -> dict:
    """Batch purge for scheduled cleanup (idempotent)."""
    now = now or timezone.now()
    qs = ExamModerationRequest.objects.filter(
        status="MODERATION_APPROVED",
        secure_uploads_purged_at__isnull=True,
        final_export_available_until__lt=now,
    )
    processed = 0
    purged = 0
    for req in qs.iterator():
        processed += 1
        if purge_if_final_export_window_expired(req, actor=req.owner, audit_fn=audit_fn):
            purged += 1
    return {"processed": processed, "purged": purged}


def ensure_final_export_state(
    req: ExamModerationRequest,
    *,
    actor: User | None,
    audit_fn: AuditFn | None,
) -> ExamModerationRequest:
    """Lazy expiry purge on page/view access."""
    if audit_fn and final_export_window_expired(req):
        purge_if_final_export_window_expired(req, actor=actor, audit_fn=audit_fn)
        req.refresh_from_db()
    return req


def check_final_export_download(req: ExamModerationRequest, user: User) -> tuple[bool, str]:
    actor_type = final_export_actor_type(req, user)
    if not actor_type:
        return False, "Final export is not available for your role."
    if req.status != "MODERATION_APPROVED":
        return False, "Final export is not available yet."
    if secure_uploads_purged(req):
        if req.final_export_expired_at:
            return False, "Final export window expired. Secure uploads were automatically purged."
        if both_final_export_actors_downloaded(req):
            return False, "Secure uploads have been removed after final export."
        return False, "Secure uploads have already been purged."
    if not req.final_export_available_until:
        return False, "Final export is not available yet."
    if final_export_window_expired(req):
        return False, "Final export window has expired."
    if has_actor_already_downloaded(req, actor_type):
        return False, "You have already downloaded the final approved package."
    if not has_active_secure_uploads(req):
        return False, "Final export is not available yet."
    return True, ""


def mark_final_export_downloaded(
    req: ExamModerationRequest,
    *,
    user: User,
    actor_type: str,
) -> list[str]:
    now = timezone.now()
    update_fields: list[str] = []
    if actor_type == ACTOR_LECTURER:
        req.final_export_lecturer_downloaded_at = now
        req.final_export_lecturer_downloaded_by = user
        update_fields.extend(
            ["final_export_lecturer_downloaded_at", "final_export_lecturer_downloaded_by"]
        )
    elif actor_type == ACTOR_HOU:
        req.final_export_hou_downloaded_at = now
        req.final_export_hou_downloaded_by = user
        update_fields.extend(["final_export_hou_downloaded_at", "final_export_hou_downloaded_by"])
    if not req.final_export_downloaded_at:
        req.final_export_downloaded_at = now
        req.final_export_downloaded_by = user
        update_fields.extend(["final_export_downloaded_at", "final_export_downloaded_by"])
    if update_fields:
        req.save(update_fields=update_fields)
    return update_fields


def final_export_redirect_url(req: ExamModerationRequest, user: User) -> str:
    from django.urls import reverse

    actor_type = final_export_actor_type(req, user)
    if actor_type == ACTOR_HOU:
        return reverse("exam_moderation_final_export_page", args=[req.pk])
    return reverse("exam_moderation_edit", args=[req.pk])


def build_final_export_ui_context(
    req: ExamModerationRequest,
    user: User,
    *,
    audit_fn: AuditFn | None = None,
) -> dict:
    if audit_fn:
        ensure_final_export_state(req, actor=user, audit_fn=audit_fn)

    actor_type = final_export_actor_type(req, user)
    empty = {
        "final_export_show_card": False,
        "final_export_can_download": False,
        "final_export_status_message": "",
        "final_export_available_until": req.final_export_available_until,
        "final_export_downloaded_at": req.final_export_downloaded_at,
        "final_export_purged_at": req.secure_uploads_purged_at,
        "final_export_lecturer_downloaded_at": req.final_export_lecturer_downloaded_at,
        "final_export_hou_downloaded_at": req.final_export_hou_downloaded_at,
        "final_export_actor_type": actor_type,
        "final_export_user_already_downloaded": False,
    }
    show_card = (
        req.status == "MODERATION_APPROVED"
        and actor_type is not None
        and request_has_secure_exam_storage(req)
    )
    if not show_card:
        return empty

    user_already = has_actor_already_downloaded(req, actor_type) if actor_type else False
    can_download = False
    status_message = ""

    if secure_uploads_purged(req):
        if both_final_export_actors_downloaded(req):
            status_message = (
                "Final package downloaded by lecturer and Head of Unit. Secure uploads were purged."
            )
        elif req.final_export_expired_at:
            status_message = (
                "Final export window expired. Secure uploads were automatically purged."
            )
        else:
            status_message = "Secure uploads have been removed after final export."
    elif final_export_window_expired(req):
        status_message = "Final export window expired."
    elif user_already:
        status_message = "You have already downloaded the final approved package."
    elif req.final_export_available_until:
        allowed, msg = check_final_export_download(req, user)
        can_download = allowed
        if can_download:
            status_message = (
                "Available once within 24 hours after PC approval. "
                "Lecturer and Head of Unit each download once; secure uploads purge "
                "after both downloads or when the window expires."
            )
        else:
            status_message = msg or "Final export is not available yet."
    else:
        status_message = "Final export is not available yet."

    return {
        "final_export_show_card": True,
        "final_export_can_download": can_download,
        "final_export_status_message": status_message,
        "final_export_available_until": req.final_export_available_until,
        "final_export_downloaded_at": req.final_export_downloaded_at,
        "final_export_purged_at": req.secure_uploads_purged_at,
        "final_export_lecturer_downloaded_at": req.final_export_lecturer_downloaded_at,
        "final_export_hou_downloaded_at": req.final_export_hou_downloaded_at,
        "final_export_actor_type": actor_type,
        "final_export_user_already_downloaded": user_already,
        "final_export_download_url": reverse_final_package_download(req),
    }


def reverse_final_package_download(req: ExamModerationRequest) -> str:
    from django.urls import reverse

    return reverse("exam_moderation_final_package_download", args=[req.pk])


def _is_pdf(content_type: str, filename: str) -> bool:
    ct = (content_type or "").lower()
    if "pdf" in ct:
        return True
    return (filename or "").lower().endswith(".pdf")


def _safe_archive_name(original: str, *, default: str) -> str:
    base = (original or default).replace("\\", "/").split("/")[-1]
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in base)
    return safe or default


def _stamped_exam_pdf_if_supported(req: ExamModerationRequest, version: int) -> tuple[bytes | None, str, str | None]:
    paper = get_active_secure_paper(req, version)
    if not paper:
        return None, "", "No active secure upload for this version."
    filename = _safe_archive_name(
        paper.original_filename,
        default=f"Exam_Paper_V{version}.pdf",
    )
    if not _is_pdf(paper.content_type or "", paper.original_filename):
        try:
            raw = read_exam_paper_plain_bytes_approved(req, version=version)
        except SecurePaperAccessError as exc:
            return None, filename, str(exc)
        return raw, filename, "Included original file (stamping supports PDF only)."

    try:
        pdf_bytes = read_exam_paper_plain_bytes_approved(req, version=version)
    except SecurePaperAccessError as exc:
        return None, filename, str(exc)

    mod_name = _staff_display_name(req.moderator)
    pc_name = _staff_display_name(req.program_coordinator)
    try:
        stamped = stamp_exam_paper_initials(
            pdf_bytes,
            moderator_name=mod_name,
            program_coordinator_name=pc_name,
        )
    except Exception as exc:
        return pdf_bytes, filename, f"Stamping unavailable ({exc.__class__.__name__}); included unstamped PDF."
    stamped_name = filename
    if not stamped_name.lower().endswith(".pdf"):
        stamped_name = f"Exam_Paper_V{version}_Stamped.pdf"
    elif "_Stamped" not in stamped_name:
        base = stamped_name.rsplit(".", 1)[0]
        stamped_name = f"{base}_Stamped.pdf"
    return stamped, stamped_name, None


def build_final_package_zip_bytes(
    req: ExamModerationRequest,
    actor: User,
    *,
    actor_type: str | None = None,
) -> tuple[bytes, str, list[str], list[dict]]:
    included: list[str] = []
    missing: list[dict] = []
    buffer = io.BytesIO()

    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for version, label in (
            (SecureExamPaper.VERSION_EXAM_1, "Exam Paper Version 1 (stamped PDF)"),
            (SecureExamPaper.VERSION_EXAM_2, "Exam Paper Version 2 (stamped PDF)"),
        ):
            if not get_active_secure_paper(req, version):
                missing.append({"name": label, "reason": "Not uploaded."})
                continue
            data, arcname, note = _stamped_exam_pdf_if_supported(req, version)
            if data is None:
                missing.append({"name": label, "reason": note or "Unavailable."})
                continue
            zf.writestr(arcname, data)
            included.append(arcname)
            if note:
                missing.append({"name": label, "reason": note})

        key_paper = get_active_secure_paper(req, SecureExamPaper.VERSION_KEY_ANSWERS)
        if key_paper:
            try:
                key_bytes = read_exam_paper_plain_bytes_approved(
                    req, version=SecureExamPaper.VERSION_KEY_ANSWERS
                )
            except SecurePaperAccessError as exc:
                missing.append({"name": "Answer Key", "reason": str(exc)})
            else:
                key_name = _safe_archive_name(
                    key_paper.original_filename,
                    default="Answer_Key.pdf",
                )
                zf.writestr(key_name, key_bytes)
                included.append(key_name)
        else:
            missing.append({"name": "Answer Key", "reason": "Not uploaded."})

        if req.tos_snapshot:
            try:
                tos_bytes = generate_tos_docx_bytes(req)
            except FileNotFoundError:
                missing.append({"name": "Table of Specifications (DOCX)", "reason": "Template not available."})
            except Exception as exc:
                missing.append(
                    {
                        "name": "Table of Specifications (DOCX)",
                        "reason": f"Generation failed ({exc.__class__.__name__}).",
                    }
                )
            else:
                tos_name = f"ToS-{_sanitize_filename_part(req.course_code)}.docx"
                zf.writestr(tos_name, tos_bytes)
                included.append(tos_name)
        else:
            missing.append({"name": "Table of Specifications (DOCX)", "reason": "No ToS snapshot."})

        if req.moderation_form_moderator_signature_id and req.moderation_form_pc_signature_id:
            try:
                mf_bytes = generate_moderation_form_docx_bytes(req)
            except FileNotFoundError:
                missing.append({"name": "Moderation Form (DOCX)", "reason": "Template not available."})
            except Exception as exc:
                missing.append(
                    {
                        "name": "Moderation Form (DOCX)",
                        "reason": f"Generation failed ({exc.__class__.__name__}).",
                    }
                )
            else:
                mf_name = f"ModerationForm-{_sanitize_filename_part(req.course_code)}.docx"
                zf.writestr(mf_name, mf_bytes)
                included.append(mf_name)
        else:
            missing.append({"name": "Moderation Form (DOCX)", "reason": "Signatures incomplete."})

        resolved_actor_type = actor_type or final_export_actor_type(req, actor) or "UNKNOWN"
        manifest = _build_manifest(req, actor, resolved_actor_type, included, missing)
        zf.writestr("MANIFEST.txt", manifest.encode("utf-8"))
        included.append("MANIFEST.txt")

    exam_type = _sanitize_filename_part(req.template_used_for or "EXAM", fallback="EXAM")
    course_code = _sanitize_filename_part(req.course_code, fallback="course")
    year = _sanitize_filename_part(req.academic_year, fallback="year")
    semester = _sanitize_filename_part(req.semester, fallback="sem")
    zip_filename = f"{course_code}_{exam_type}_{year}_{semester}_Final_Exam_Package.zip"

    return buffer.getvalue(), zip_filename, included, missing


def _build_manifest(
    req: ExamModerationRequest,
    actor: User,
    actor_type: str,
    included: list[str],
    missing: list[dict],
) -> str:
    lines = [
        "UTAS Companion — Final Approved Exam Package",
        "",
        f"Course code: {req.course_code}",
        f"Course title: {req.course_title}",
        f"Academic year: {req.academic_year}",
        f"Semester: {req.semester}",
        f"Moderation request ID: {req.pk}",
        f"Generated: {timezone.now().isoformat()}",
        f"Downloaded by: {_staff_display_name(actor)} (user id {actor.pk}, role {actor_type})",
        "",
        "Included documents:",
    ]
    for name in included:
        lines.append(f"  - {name}")
    lines.append("")
    lines.append("Missing or unavailable documents:")
    if missing:
        for item in missing:
            lines.append(f"  - {item.get('name', 'Unknown')}: {item.get('reason', 'Unavailable')}")
    else:
        lines.append("  (none)")
    lines.append("")
    lines.append(
        "Sensitive uploaded exam files are purged automatically after both lecturer and "
        "Head of Unit have downloaded once, or when the 24-hour export window expires."
    )
    return "\n".join(lines) + "\n"
