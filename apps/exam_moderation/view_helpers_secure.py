"""View-layer helpers for secure exam paper access (EM-SEC-4B package secret)."""

from __future__ import annotations

from django.contrib import messages
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse

from apps.artifacts.models import Artifact

from .forms import (
    ExamPaperUnlockForm,
    ExamPaperUploadForm,
    ExamPaperVersion2UploadForm,
    SupportingDocumentsUploadForm,
)
from .models import ExamModerationRequest, SecureExamPaper
from .package_secret import (
    decrypt_paper_with_package_secret,
    get_package_secret,
    has_active_secure_uploads,
    has_legacy_grants_without_package,
    uses_shared_package_secret,
    user_may_manage_package_secret,
    user_may_package_unlock,
    verify_package_access_key,
)
from .paper_access import (
    decrypt_with_grant,
    exam_paper_version_from_kind,
    find_active_grant_for_unlock,
    get_active_secure_paper,
    has_exam_paper_v1,
    has_exam_paper_v2,
    has_key_answers,
    read_legacy_artifact_bytes,
    store_encrypted_exam_paper_upload,
    user_may_use_grant,
)
from .secure_papers import SecurePaperAccessError

SESSION_PACKAGE_UNLOCK = "exam_moderation_package_unlock"
SESSION_ONE_TIME_PACKAGE_SECRET = "exam_moderation_one_time_package_secret"
SESSION_UNLOCKED_PAPER_IDS = "exam_moderation_unlocked_paper_ids"


def _package_session_key(req_id: int, user_id: int) -> str:
    return f"{req_id}:{user_id}"


def clear_package_unlock_session(session, *, req_id: int | None = None, user_id: int | None = None) -> None:
    bag = dict(session.get(SESSION_PACKAGE_UNLOCK) or {})
    if not bag:
        return
    if req_id is None and user_id is None:
        session.pop(SESSION_PACKAGE_UNLOCK, None)
        session.modified = True
        return
    keys_to_drop = []
    for key in bag:
        parts = key.split(":", 1)
        if len(parts) != 2:
            keys_to_drop.append(key)
            continue
        rid, uid = parts
        if req_id is not None and str(req_id) != rid:
            continue
        if user_id is not None and str(user_id) != uid:
            continue
        keys_to_drop.append(key)
    for key in keys_to_drop:
        bag.pop(key, None)
    if bag:
        session[SESSION_PACKAGE_UNLOCK] = bag
    else:
        session.pop(SESSION_PACKAGE_UNLOCK, None)
    session.modified = True


def clear_legacy_paper_unlock_session(session) -> None:
    session.pop(SESSION_UNLOCKED_PAPER_IDS, None)
    session.modified = True


def mark_package_unlocked(
    session,
    *,
    req_id: int,
    user_id: int,
    generation: int,
    role: str,
) -> None:
    bag = dict(session.get(SESSION_PACKAGE_UNLOCK) or {})
    bag[_package_session_key(req_id, user_id)] = {
        "generation": generation,
        "role": role,
    }
    session[SESSION_PACKAGE_UNLOCK] = bag
    session.modified = True


def is_package_unlocked(session, req: ExamModerationRequest, user_id: int) -> bool:
    pkg = get_package_secret(req)
    if not pkg or pkg.access_model != "SHARED_SECRET":
        return False
    bag = session.get(SESSION_PACKAGE_UNLOCK) or {}
    entry = bag.get(_package_session_key(req.pk, user_id))
    if not entry:
        return False
    return int(entry.get("generation", 0)) == pkg.generation


def stash_one_time_package_secret(session, *, req_id: int, access_key: str) -> None:
    session[SESSION_ONE_TIME_PACKAGE_SECRET] = {"request_id": req_id, "access_key": access_key}
    session.modified = True


def pop_one_time_package_secret(session, req_id: int) -> str | None:
    entry = session.pop(SESSION_ONE_TIME_PACKAGE_SECRET, None)
    if not entry or entry.get("request_id") != req_id:
        return None
    return entry.get("access_key")


def secure_document_label(version: int) -> str:
    if version == SecureExamPaper.VERSION_KEY_ANSWERS:
        return "Key answers / marking scheme"
    if version == SecureExamPaper.VERSION_EXAM_2:
        return "Exam paper — Version 2"
    return "Exam paper — Version 1"


def package_unlock_url(req: ExamModerationRequest) -> str:
    return reverse("exam_moderation_package_unlock", args=[req.pk])


def exam_paper_submission_links(req: ExamModerationRequest, file_kind: str) -> dict:
    from .final_export import secure_uploads_purged

    version = exam_paper_version_from_kind(file_kind)
    ui = secure_paper_ui_fields(req, version=version)
    if not ui.get("has_artifact"):
        return {"uploaded": False}
    if ui.get("purged") or secure_uploads_purged(req):
        return {
            "uploaded": True,
            "secure_encrypted": True,
            "purged": True,
            "metadata_only": True,
            "display_name": ui.get("display_name", ""),
        }
    if ui.get("secure_encrypted"):
        links = {
            "uploaded": True,
            "secure_encrypted": True,
            "view_url": reverse(
                "exam_moderation_submission_file_view",
                args=[req.pk, file_kind],
            ),
            "open_in_new_tab": True,
        }
        if uses_shared_package_secret(req):
            links["package_unlock_url"] = package_unlock_url(req)
            links["needs_package_unlock"] = True
        else:
            links["unlock_url"] = reverse(
                "exam_moderation_exam_paper_unlock",
                args=[req.pk, file_kind],
            )
        return links
    return {
        "uploaded": True,
        "secure_encrypted": False,
        "view_url": reverse(
            "exam_moderation_submission_file_view",
            args=[req.pk, file_kind],
        ),
        "open_in_new_tab": True,
    }


def get_purged_or_active_secure_paper(req: ExamModerationRequest, version: int) -> SecureExamPaper | None:
    paper = get_active_secure_paper(req, version)
    if paper:
        return paper
    return (
        SecureExamPaper.objects.filter(
            moderation_request=req,
            version=version,
            purged_at__isnull=False,
        )
        .order_by("-uploaded_at")
        .first()
    )


def secure_paper_ui_fields(req: ExamModerationRequest, version: int = 1) -> dict:
    from .final_export import secure_uploads_purged

    paper = get_active_secure_paper(req, version)
    if paper:
        return {
            "display_name": paper.original_filename,
            "has_artifact": True,
            "secure_encrypted": True,
            "secure_paper_id": paper.pk,
            "version": version,
            "purged": False,
        }
    purged_paper = (
        SecureExamPaper.objects.filter(
            moderation_request=req,
            version=version,
            purged_at__isnull=False,
        )
        .order_by("-uploaded_at")
        .first()
    )
    if purged_paper or secure_uploads_purged(req):
        if purged_paper:
            return {
                "display_name": purged_paper.original_filename,
                "has_artifact": True,
                "secure_encrypted": True,
                "secure_paper_id": purged_paper.pk,
                "version": version,
                "purged": True,
            }
    if version == SecureExamPaper.VERSION_KEY_ANSWERS:
        art = req.supporting_documents_artifact
    elif version == SecureExamPaper.VERSION_EXAM_2:
        art = req.exam_paper_version_2_artifact
    else:
        art = req.exam_paper_artifact
    has_file = bool(art and art.file)
    return {
        "display_name": (art.original_name or art.file.name) if has_file else "",
        "has_artifact": has_file,
        "secure_encrypted": False,
        "secure_paper_id": None,
        "version": version,
    }


def build_package_secret_ui_context(
    req: ExamModerationRequest,
    session,
    *,
    user=None,
) -> dict:
    pkg = get_package_secret(req)
    has_secure = has_active_secure_uploads(req)
    one_time = pop_one_time_package_secret(session, req.pk)
    can_manage = user_may_manage_package_secret(user, req) if user else False
    return {
        "package_secret": pkg,
        "package_secret_has_secure_uploads": has_secure,
        "package_secret_one_time_key": one_time,
        "package_secret_legacy_banner": has_legacy_grants_without_package(req),
        "package_secret_can_manage": can_manage,
        "package_secret_needs_generation": has_secure and not pkg,
        "package_secret_panel_visible": bool(can_manage or has_secure),
        "package_secret_awaiting_upload": bool(can_manage and not has_secure),
    }


def process_edit_secure_uploads_from_post(
    request,
    req: ExamModerationRequest,
    *,
    audit_fn,
    flash_message: bool = True,
) -> tuple[int, object, object, object]:
    """
    Encrypt submission PDFs from an edit POST.

    Runs independently of ExamModerationEditorForm validity so uploads are not
    dropped when other fields fail validation.
    """
    upload_form = ExamPaperUploadForm(request.POST, request.FILES)
    upload_form_v2 = ExamPaperVersion2UploadForm(request.POST, request.FILES)
    supporting_form = SupportingDocumentsUploadForm(request.POST, request.FILES)
    secure_upload_count = 0

    if request.FILES.get("supporting_file"):
        if supporting_form.is_valid():
            f2 = supporting_form.cleaned_data.get("supporting_file")
            if f2:
                process_encrypted_exam_upload(
                    request,
                    req,
                    f2,
                    version=SecureExamPaper.VERSION_KEY_ANSWERS,
                    audit_fn=audit_fn,
                    show_message=False,
                )
                secure_upload_count += 1
        else:
            for err in supporting_form.errors.get("supporting_file", []):
                messages.error(request, f"Key answers upload: {err}")

    if request.FILES.get("file"):
        if upload_form.is_valid():
            f = upload_form.cleaned_data.get("file")
            if f:
                process_encrypted_exam_upload(
                    request, req, f, version=1, audit_fn=audit_fn, show_message=False
                )
                secure_upload_count += 1
        else:
            for err in upload_form.errors.get("file", []):
                messages.error(request, f"Exam paper Version 1 upload: {err}")

    if request.FILES.get("version_2_file"):
        if upload_form_v2.is_valid():
            f_v2 = upload_form_v2.cleaned_data.get("version_2_file")
            if f_v2:
                process_encrypted_exam_upload(
                    request, req, f_v2, version=2, audit_fn=audit_fn, show_message=False
                )
                secure_upload_count += 1
        else:
            for err in upload_form_v2.errors.get("version_2_file", []):
                messages.error(request, f"Exam paper Version 2 upload: {err}")

    if secure_upload_count and flash_message:
        flash_consolidated_secure_upload_message(
            request, req, upload_count=secure_upload_count
        )

    return secure_upload_count, upload_form, upload_form_v2, supporting_form


def process_encrypted_exam_upload(
    request,
    req: ExamModerationRequest,
    uploaded_file,
    *,
    version: int,
    audit_fn,
    show_message: bool = True,
) -> None:
    plain = uploaded_file.read()
    default_name = (
        "key_answers.pdf"
        if version == SecureExamPaper.VERSION_KEY_ANSWERS
        else f"exam_paper_v{version}.pdf"
    )
    filename = uploaded_file.name or default_name
    content_type = getattr(uploaded_file, "content_type", None) or "application/pdf"
    paper = store_encrypted_exam_paper_upload(
        req,
        version=version,
        plain_bytes=plain,
        original_filename=filename,
        content_type=content_type,
        uploaded_by=request.user,
    )
    if version == SecureExamPaper.VERSION_KEY_ANSWERS:
        old_id = req.supporting_documents_artifact_id
        req.supporting_documents_artifact = None
        req.save(update_fields=["supporting_documents_artifact"])
    elif version == SecureExamPaper.VERSION_EXAM_2:
        old_id = req.exam_paper_version_2_artifact_id
        req.exam_paper_version_2_artifact = None
        req.save(update_fields=["exam_paper_version_2_artifact"])
    else:
        old_id = req.exam_paper_artifact_id
        req.exam_paper_artifact = None
        req.save(update_fields=["exam_paper_artifact"])
    if old_id:
        Artifact.objects.filter(pk=old_id).delete()

    audit_fn(
        request.user,
        "EXAM_PAPER_ENCRYPTED_UPLOADED",
        "SecureExamPaper",
        paper.pk,
        after={
            "moderation_request_id": req.pk,
            "paper_id": paper.pk,
            "version": version,
            "filename": filename,
            "uploader_id": request.user.pk,
            "course_code": req.course_code,
        },
    )
    if show_message:
        pkg = get_package_secret(req)
        if pkg and pkg.access_model == "SHARED_SECRET":
            messages.success(
                request,
                "Document uploaded and encrypted. The current shared package key unlocks this file for your moderator and Program Coordinator.",
            )
        else:
            messages.success(
                request,
                "Document uploaded and encrypted. Click Upload and Encrypt to generate the secure package key.",
            )


def flash_consolidated_secure_upload_message(
    request,
    req: ExamModerationRequest,
    *,
    upload_count: int,
) -> None:
    """One success message after multiple encrypted uploads in the same save."""
    if upload_count <= 0:
        return
    label = "document" if upload_count == 1 else "documents"
    pkg = get_package_secret(req)
    if pkg and pkg.access_model == "SHARED_SECRET":
        messages.success(
            request,
            f"{upload_count} {label} uploaded and encrypted. The current shared package key unlocks them for your moderator and Program Coordinator.",
        )
    else:
        messages.success(
            request,
            f"{upload_count} {label} uploaded and encrypted. Click Upload and Encrypt to generate the secure package key.",
        )


def package_unlock_view(request, req: ExamModerationRequest, audit_fn):
    from .final_export import secure_uploads_purged

    if secure_uploads_purged(req):
        return HttpResponseForbidden("Exam uploads removed after final export.")

    if not uses_shared_package_secret(req):
        raise Http404("Shared package key is not configured for this request.")

    pkg = get_package_secret(req)
    assert pkg is not None

    allowed, role = user_may_package_unlock(request.user, req)
    if not allowed:
        return HttpResponseForbidden("Not allowed.")

    if is_package_unlocked(request.session, req, request.user.id):
        cancel_url = _reviewer_cancel_url(req, request.user)
        return render(
            request,
            "exam_moderation/package_unlock.html",
            {
                "request_obj": req,
                "already_unlocked": True,
                "cancel_url": cancel_url,
            },
        )

    cancel_url = _reviewer_cancel_url(req, request.user)
    unlock_error = None
    form = ExamPaperUnlockForm()
    if request.method == "POST":
        form = ExamPaperUnlockForm(request.POST)
        if form.is_valid():
            access_key = (form.cleaned_data["access_key"] or "").strip()
            if not verify_package_access_key(access_key, pkg):
                unlock_error = SecurePaperAccessError.default_message
                audit_fn(
                    request.user,
                    "EXAM_PACKAGE_UNLOCK_DENIED",
                    "ExamModerationPackageSecret",
                    pkg.pk,
                    after={
                        "moderation_request_id": req.pk,
                        "package_secret_id": pkg.pk,
                        "generation": pkg.generation,
                        "actor_id": request.user.pk,
                        "actor_role": role,
                        "reason": "invalid_key",
                        "course_code": req.course_code,
                    },
                )
            else:
                papers = SecureExamPaper.objects.filter(moderation_request=req, is_active=True)
                try:
                    for paper in papers:
                        decrypt_paper_with_package_secret(paper, access_key, pkg)
                except SecurePaperAccessError:
                    unlock_error = SecurePaperAccessError.default_message
                    audit_fn(
                        request.user,
                        "EXAM_PACKAGE_UNLOCK_DENIED",
                        "ExamModerationPackageSecret",
                        pkg.pk,
                        after={
                            "moderation_request_id": req.pk,
                            "package_secret_id": pkg.pk,
                            "generation": pkg.generation,
                            "actor_id": request.user.pk,
                            "actor_role": role,
                            "reason": "decrypt_failed",
                            "course_code": req.course_code,
                        },
                    )
                else:
                    mark_package_unlocked(
                        request.session,
                        req_id=req.pk,
                        user_id=request.user.id,
                        generation=pkg.generation,
                        role=role or "",
                    )
                    audit_fn(
                        request.user,
                        "EXAM_PACKAGE_UNLOCK_GRANTED",
                        "ExamModerationPackageSecret",
                        pkg.pk,
                        after={
                            "moderation_request_id": req.pk,
                            "package_secret_id": pkg.pk,
                            "generation": pkg.generation,
                            "actor_id": request.user.pk,
                            "actor_role": role,
                            "course_code": req.course_code,
                        },
                    )
                    return redirect(cancel_url)

    return render(
        request,
        "exam_moderation/package_unlock.html",
        {
            "request_obj": req,
            "unlock_form": form,
            "unlock_error": unlock_error,
            "cancel_url": cancel_url,
        },
    )


def _reviewer_cancel_url(req: ExamModerationRequest, user) -> str:
    if user.id == req.program_coordinator_id:
        return reverse("exam_moderation_review", args=[req.pk])
    return reverse("exam_moderation_moderator_view", args=[req.pk])


def is_legacy_paper_unlocked(session, paper_id: int) -> bool:
    return paper_id in (session.get(SESSION_UNLOCKED_PAPER_IDS) or [])


def _legacy_paper_unlocked(session, paper_id: int) -> bool:
    return is_legacy_paper_unlocked(session, paper_id)


def _mark_legacy_paper_unlocked(session, paper_id: int) -> None:
    unlocked = set(session.get(SESSION_UNLOCKED_PAPER_IDS) or [])
    unlocked.add(paper_id)
    session[SESSION_UNLOCKED_PAPER_IDS] = list(unlocked)
    session.modified = True


def exam_paper_unlock_view(request, req: ExamModerationRequest, file_kind: str, audit_fn):
    from .final_export import secure_uploads_purged

    if secure_uploads_purged(req):
        return HttpResponseForbidden("Exam uploads removed after final export.")

    if uses_shared_package_secret(req):
        return redirect("exam_moderation_package_unlock", pk=req.pk)

    version = exam_paper_version_from_kind(file_kind)
    paper = get_active_secure_paper(req, version)
    if not paper:
        raise Http404("File not uploaded.")

    from .paper_access import user_may_access_secure_submission_files

    if not user_may_access_secure_submission_files(request.user, req):
        return HttpResponseForbidden("Not allowed.")

    if is_legacy_paper_unlocked(request.session, paper.pk):
        return redirect("exam_moderation_submission_file_view", pk=req.pk, file_kind=file_kind)

    cancel_url = _reviewer_cancel_url(req, request.user)
    unlock_error = None
    form = ExamPaperUnlockForm()
    if request.method == "POST":
        form = ExamPaperUnlockForm(request.POST)
        if form.is_valid():
            access_key = (form.cleaned_data["access_key"] or "").strip()
            grant = find_active_grant_for_unlock(paper, request.user, req)
            if not grant or not user_may_use_grant(request.user, req, grant):
                unlock_error = SecurePaperAccessError.default_message
                audit_fn(
                    request.user,
                    "EXAM_PAPER_ACCESS_DENIED",
                    "SecureExamPaper",
                    paper.pk,
                    after={
                        "moderation_request_id": req.pk,
                        "paper_id": paper.pk,
                        "course_code": req.course_code,
                        "reason": "role_or_grant",
                    },
                )
            else:
                try:
                    decrypt_with_grant(grant, access_key)
                except SecurePaperAccessError:
                    unlock_error = SecurePaperAccessError.default_message
                    audit_fn(
                        request.user,
                        "EXAM_PAPER_ACCESS_DENIED",
                        "SecureExamPaper",
                        paper.pk,
                        after={
                            "moderation_request_id": req.pk,
                            "paper_id": paper.pk,
                            "grant_id": grant.pk,
                            "course_code": req.course_code,
                            "reason": "invalid_key",
                        },
                    )
                else:
                    _mark_legacy_paper_unlocked(request.session, paper.pk)
                    audit_fn(
                        request.user,
                        "EXAM_PAPER_ACCESS_GRANTED",
                        "SecureExamPaper",
                        paper.pk,
                        after={
                            "moderation_request_id": req.pk,
                            "paper_id": paper.pk,
                            "grant_id": grant.pk,
                            "recipient_id": request.user.pk,
                            "course_code": req.course_code,
                        },
                    )
                    return redirect(
                        "exam_moderation_submission_file_view",
                        pk=req.pk,
                        file_kind=file_kind,
                    )

    return render(
        request,
        "exam_moderation/exam_paper_unlock.html",
        {
            "request_obj": req,
            "unlock_form": form,
            "unlock_error": unlock_error,
            "paper_label": secure_document_label(version),
            "cancel_url": cancel_url,
        },
    )


def read_submission_exam_bytes(
    request,
    req: ExamModerationRequest,
    file_kind: str,
) -> tuple[bytes, str, str]:
    from .final_export import secure_uploads_purged

    if secure_uploads_purged(req):
        raise SecurePaperAccessError("Exam uploads removed after final export.")

    version = exam_paper_version_from_kind(file_kind)
    paper = get_active_secure_paper(req, version)
    if paper:
        if uses_shared_package_secret(req):
            if not is_package_unlocked(request.session, req, request.user.id):
                raise SecurePaperAccessError("locked")
        elif not is_legacy_paper_unlocked(request.session, paper.pk):
            raise SecurePaperAccessError("locked")
        else:
            grant = find_active_grant_for_unlock(paper, request.user, req)
            if not grant:
                raise SecurePaperAccessError("locked")

        from .secure_papers import decrypt_exam_file_with_dek, storage_unwrap_dek

        paper.encrypted_file.open("rb")
        try:
            ciphertext = paper.encrypted_file.read()
        finally:
            paper.encrypted_file.close()
        dek = storage_unwrap_dek(
            bytes(paper.storage_wrap_nonce),
            bytes(paper.storage_wrapped_dek),
            paper.pk,
        )
        plain = decrypt_exam_file_with_dek(
            ciphertext,
            dek=dek,
            nonce=bytes(paper.file_nonce),
            aad_context=paper.aad_context,
        )
        return (
            plain,
            paper.original_filename,
            paper.content_type or "application/pdf",
        )
    if version == SecureExamPaper.VERSION_KEY_ANSWERS:
        art = req.supporting_documents_artifact
    elif version == SecureExamPaper.VERSION_EXAM_2:
        art = req.exam_paper_version_2_artifact
    else:
        art = req.exam_paper_artifact
    if not art or not art.file:
        raise Http404("File not uploaded.")
    return (
        read_legacy_artifact_bytes(art),
        art.original_name or art.file.name.split("/")[-1] or "file.pdf",
        art.mime_type or "application/octet-stream",
    )


def request_has_exam_paper(req: ExamModerationRequest, version: int = 1) -> bool:
    return has_exam_paper_v1(req) if version == 1 else has_exam_paper_v2(req)


def submission_file_audit_payload(
    req: ExamModerationRequest,
    *,
    file_kind: str,
    paper_id: int | None,
    actor_role: str | None,
) -> dict:
    pkg = get_package_secret(req)
    payload = {
        "moderation_request_id": req.pk,
        "file_kind": file_kind,
        "version": exam_paper_version_from_kind(file_kind),
        "secure_exam_paper_id": paper_id,
        "course_code": req.course_code,
    }
    if pkg:
        payload["package_secret_id"] = pkg.pk
        payload["generation"] = pkg.generation
    if actor_role:
        payload["actor_role"] = actor_role
    return payload


def enrich_submission_files_review_context(
    request,
    req: ExamModerationRequest,
    ctx: dict,
    *,
    audit_fn,
) -> dict:
    from .final_export import build_final_export_ui_context, request_has_secure_exam_storage

    ctx["request_has_secure_exam_storage"] = request_has_secure_exam_storage(req)
    ctx["secure_uploads_purged"] = bool(req.secure_uploads_purged_at)
    ctx["key_answers_links"] = exam_paper_submission_links(req, "key_answers")
    ctx["exam_paper_v1_links"] = exam_paper_submission_links(req, "exam_paper_v1")
    ctx["exam_paper_v2_links"] = exam_paper_submission_links(req, "exam_paper_v2")
    ctx["secure_exam_paper_v1"] = secure_paper_ui_fields(req, version=1)
    ctx["secure_exam_paper_v2"] = secure_paper_ui_fields(req, version=2)
    ctx["secure_key_answers"] = secure_paper_ui_fields(
        req, version=SecureExamPaper.VERSION_KEY_ANSWERS
    )
    ctx.update(build_final_export_ui_context(req, request.user, audit_fn=audit_fn))
    return ctx
