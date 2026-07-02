from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.role_policy import can_manage_department_resources
from apps.workflows.audit_log import create_audit_log

from . import services as dept_svc
from .forms import DepartmentResourceDocumentForm, DepartmentResourceSectionForm
from .models import DepartmentResourceDocument, DepartmentResourceSection


def _audit_department_resource(
    actor,
    action: str,
    entity_type: str,
    entity_id: int,
    *,
    before=None,
    after=None,
):
    create_audit_log(
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before=before,
        after=after,
    )


@login_required
def resource_list(request):
    sections = dept_svc.visible_sections_for_user(request.user)
    rows = []
    for section in sections:
        docs = [doc for doc in section.documents.all() if doc.is_active]
        if docs:
            rows.append((section, docs))
    return render(
        request,
        "department_resources/list.html",
        {"section_rows": rows},
    )


def _require_manager(user):
    if not can_manage_department_resources(user):
        raise PermissionDenied("You do not have access to manage department resources.")


def _require_manage_section(user, section: DepartmentResourceSection) -> None:
    _require_manager(user)
    if not dept_svc.user_can_manage_section(user, section):
        raise PermissionDenied("You do not have access to manage this resource section.")


def _require_manage_document(user, document: DepartmentResourceDocument) -> None:
    _require_manager(user)
    if not dept_svc.user_can_manage_document(user, document):
        raise PermissionDenied("You do not have access to manage this document.")


@login_required
def manage_resources(request):
    _require_manager(request.user)
    sections = dept_svc.manageable_sections_for_user(request.user)
    return render(
        request,
        "department_resources/manage.html",
        {"sections": sections},
    )


@login_required
def section_create(request):
    _require_manager(request.user)
    if request.method == "POST":
        form = DepartmentResourceSectionForm(request.user, request.POST)
        if form.is_valid():
            section = form.save(commit=False)
            section.created_by = request.user
            section.save()
            _audit_department_resource(
                request.user,
                "DEPT_RESOURCE_SECTION_CREATED",
                "DepartmentResourceSection",
                section.pk,
                after={
                    "title": section.title,
                    "sort_order": section.sort_order,
                    "is_active": section.is_active,
                },
            )
            messages.success(request, f"Section “{section.title}” created.")
            return redirect("department_resources:manage")
    else:
        form = DepartmentResourceSectionForm(request.user)
    return render(
        request,
        "department_resources/section_form.html",
        {"form": form, "heading": "New section", "submit_label": "Create section"},
    )


@login_required
def section_edit(request, section_id: int):
    section = get_object_or_404(DepartmentResourceSection, pk=section_id)
    _require_manage_section(request.user, section)
    if request.method == "POST":
        form = DepartmentResourceSectionForm(request.user, request.POST, instance=section)
        if form.is_valid():
            before = {
                "title": section.title,
                "sort_order": section.sort_order,
                "is_active": section.is_active,
            }
            form.save()
            section.refresh_from_db()
            _audit_department_resource(
                request.user,
                "DEPT_RESOURCE_SECTION_UPDATED",
                "DepartmentResourceSection",
                section.pk,
                before=before,
                after={
                    "title": section.title,
                    "sort_order": section.sort_order,
                    "is_active": section.is_active,
                },
            )
            messages.success(request, "Section updated.")
            return redirect("department_resources:manage")
    else:
        form = DepartmentResourceSectionForm(request.user, instance=section)
    return render(
        request,
        "department_resources/section_form.html",
        {"form": form, "heading": "Edit section", "submit_label": "Save changes"},
    )


@login_required
def section_archive(request, section_id: int):
    section = get_object_or_404(DepartmentResourceSection, pk=section_id)
    _require_manage_section(request.user, section)
    if request.method == "POST":
        before = {
            "title": section.title,
            "sort_order": section.sort_order,
            "is_active": section.is_active,
        }
        section.is_active = False
        section.save(update_fields=["is_active", "updated_at"])
        section.refresh_from_db()
        _audit_department_resource(
            request.user,
            "DEPT_RESOURCE_SECTION_ARCHIVED",
            "DepartmentResourceSection",
            section.pk,
            before=before,
            after={
                "title": section.title,
                "sort_order": section.sort_order,
                "is_active": section.is_active,
            },
        )
        messages.info(request, "Section archived.")
    return redirect("department_resources:manage")


@login_required
def document_upload(request):
    _require_manager(request.user)
    if request.method == "POST":
        form = DepartmentResourceDocumentForm(request.user, request.POST, request.FILES)
        if form.is_valid():
            doc = form.save(commit=False)
            doc.uploaded_by = request.user
            uploaded = request.FILES.get("file")
            if uploaded:
                doc.original_filename = uploaded.name[:255]
            doc.save()
            _audit_department_resource(
                request.user,
                "DEPT_RESOURCE_DOCUMENT_UPLOADED",
                "DepartmentResourceDocument",
                doc.pk,
                after={
                    "title": doc.title,
                    "section_id": doc.section_id,
                    "is_active": doc.is_active,
                    "original_filename": (doc.original_filename or "")[:255],
                },
            )
            messages.success(request, f"Document “{doc.title}” uploaded.")
            return redirect("department_resources:manage")
    else:
        form = DepartmentResourceDocumentForm(request.user)
    return render(
        request,
        "department_resources/document_form.html",
        {"form": form, "heading": "Upload document", "submit_label": "Upload document"},
    )


@login_required
def document_edit(request, document_id: int):
    document = get_object_or_404(DepartmentResourceDocument, pk=document_id)
    _require_manage_document(request.user, document)
    if request.method == "POST":
        form = DepartmentResourceDocumentForm(
            request.user, request.POST, request.FILES, instance=document
        )
        if form.is_valid():
            before = {
                "title": document.title,
                "section_id": document.section_id,
                "is_active": document.is_active,
                "original_filename": (document.original_filename or "")[:255],
            }
            doc = form.save(commit=False)
            uploaded = request.FILES.get("file")
            if uploaded:
                doc.original_filename = uploaded.name[:255]
            doc.save()
            doc.refresh_from_db()
            _audit_department_resource(
                request.user,
                "DEPT_RESOURCE_DOCUMENT_UPDATED",
                "DepartmentResourceDocument",
                doc.pk,
                before=before,
                after={
                    "title": doc.title,
                    "section_id": doc.section_id,
                    "is_active": doc.is_active,
                    "original_filename": (doc.original_filename or "")[:255],
                },
            )
            messages.success(request, "Document updated.")
            return redirect("department_resources:manage")
    else:
        form = DepartmentResourceDocumentForm(request.user, instance=document)
    return render(
        request,
        "department_resources/document_form.html",
        {"form": form, "heading": "Edit document", "submit_label": "Save changes"},
    )


@login_required
def document_archive(request, document_id: int):
    document = get_object_or_404(DepartmentResourceDocument, pk=document_id)
    _require_manage_document(request.user, document)
    if request.method == "POST":
        before = {
            "title": document.title,
            "section_id": document.section_id,
            "is_active": document.is_active,
        }
        document.is_active = False
        document.save(update_fields=["is_active", "updated_at"])
        document.refresh_from_db()
        _audit_department_resource(
            request.user,
            "DEPT_RESOURCE_DOCUMENT_ARCHIVED",
            "DepartmentResourceDocument",
            document.pk,
            before=before,
            after={
                "title": document.title,
                "section_id": document.section_id,
                "is_active": document.is_active,
            },
        )
        messages.info(request, "Document archived.")
    return redirect("department_resources:manage")


@login_required
def document_download(request, document_id: int):
    doc = get_object_or_404(
        DepartmentResourceDocument.objects.select_related("section"),
        pk=document_id,
    )
    if not dept_svc.user_can_view_document(request.user, doc):
        raise PermissionDenied("Document is not available.")
    if not doc.file:
        raise PermissionDenied("Document file not available.")
    doc.file.open("rb")
    try:
        content = doc.file.read()
    finally:
        doc.file.close()
    filename = (doc.original_filename or doc.title or "resource").replace('"', "")
    resp = HttpResponse(content, content_type="application/octet-stream")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp
