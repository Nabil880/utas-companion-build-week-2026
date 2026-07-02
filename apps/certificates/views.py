import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from apps.workflows.audit_log import create_audit_log

from apps.accounts.role_policy import (
    user_may_access_certificates_module,
    user_may_create_certificate_request,
)
from apps.accounts.saved_signature import get_active_saved_signature

from .certificate_catalog import (
    categories_for_certificate_type,
    category_value_from_slug,
    cert_type_value_from_slug,
    get_category_entry,
    validate_type_category_pair,
)
from .forms import CertificateRequestScopedForm, get_certificate_recipient_formset_factory
from .models import CertificateRequest
from .policy import (
    user_can_certificate_final_docx,
    user_can_certificate_preview_docx,
    user_can_edit_certificate_request,
    user_can_hod_review_certificate,
    user_can_hou_review_certificate,
    user_can_submit_certificate_request,
    user_can_view_certificate_request,
    queryset_visible_to_user,
)
from .certificate_docx import render_certificate_docx_bytes, save_generated_docx
from .certificate_template_readiness import (
    CertificateTemplateError,
    certificate_template_available_for_request,
)

from .services import (
    CertificateTransitionError,
    hod_approve,
    hod_return,
    hou_approve,
    hou_return,
    log_certificate_action,
    org_snapshot_from_user,
    submit_request_to_hou,
    validate_ready_to_submit,
)

logger = logging.getLogger(__name__)


def _request_form_template_context(
    *,
    form,
    formset,
    certificate_request,
    is_edit: bool,
    category_entry,
    cert_type_slug: str | None,
):
    """Shared template variables for scoped certificate request forms."""
    ctx = {
        "form": form,
        "formset": formset,
        "is_edit": is_edit,
        "certificate_request": certificate_request,
        "category_entry": category_entry,
        "cert_type_slug": cert_type_slug or "",
        "locked_category_flow": True,
        "creator_branch_hint": getattr(form, "creator_branch_hint", ""),
    }
    if is_edit and certificate_request:
        ctx["flow_heading"] = f"Edit {certificate_request.get_category_display()} certificate"
        ctx["type_display"] = certificate_request.get_certificate_type_display()
        ctx["category_display"] = certificate_request.get_category_display()
    else:
        from .certificate_catalog import creation_page_heading

        ctx["flow_heading"] = creation_page_heading(category_entry)
        ctx["type_display"] = dict(CertificateRequest.CertificateType.choices).get(
            category_entry.certificate_type, category_entry.certificate_type
        )
        ctx["category_display"] = category_entry.display_label
    return ctx


def _recipient_column_visibility(recipients) -> dict[str, bool]:
    """Which recipient table columns have at least one non-empty value."""
    rows = list(recipients)
    if not rows:
        return {
            "show_type": False,
            "show_title": False,
            "show_designation": False,
            "show_organization": False,
            "show_pronoun": False,
            "show_role": False,
            "show_display_order": False,
        }

    def any_row(pred):
        return any(pred(r) for r in rows)

    return {
        "show_type": any_row(lambda r: bool((r.recipient_type or "").strip())),
        "show_title": any_row(
            lambda r: bool((r.title_prefix or "").strip())
            and (r.title_prefix or "").strip() != "NONE"
        ),
        "show_designation": any_row(lambda r: bool((r.designation or "").strip())),
        "show_organization": any_row(lambda r: bool((r.organization or "").strip())),
        "show_pronoun": any_row(lambda r: bool((r.pronoun_style or "").strip())),
        "show_role": any_row(lambda r: bool((r.role_in_activity or "").strip())),
        "show_display_order": any_row(lambda r: r.display_order not in (None, 0)),
    }


def _certificate_detail_extra_context(cert_req: CertificateRequest) -> dict:
    """Category-aware section flags and recipient column visibility for detail UI."""
    category_entry = None
    if cert_req.category:
        try:
            category_entry = get_category_entry(cert_req.category)
        except KeyError:
            pass

    activity_type_label = "Activity detail"
    if category_entry:
        activity_type_label = category_entry.request_field_labels.get(
            "activity_type", "Activity detail"
        )

    show_review_section = bool(
        cert_req.hou_reviewer_id
        or cert_req.hou_approved_at
        or cert_req.hod_reviewer_id
        or cert_req.hod_approved_at
        or cert_req.completed_at
    )

    cr = cert_req
    has_event_activity = bool(
        (cr.event_name or "").strip()
        or cr.event_date
        or cr.certificate_date
        or (cr.lecture_or_topic_title or "").strip()
        or (cr.activity_type or "").strip()
    )
    has_academic = bool(
        (cr.academic_year or "").strip()
        or (cr.semester or "").strip()
        or (cr.academic_level or "").strip()
        or (cr.specialization or "").strip()
        or (cr.project_title or "").strip()
    )
    has_org = bool((cr.external_organization or "").strip())
    has_evidence = bool(cr.supporting_evidence)

    recipient_cols = _recipient_column_visibility(cert_req.recipients.all())

    return {
        "category_entry": category_entry,
        "activity_type_label": activity_type_label,
        "show_review_section": show_review_section,
        "has_event_activity_section": has_event_activity,
        "has_academic_section": has_academic,
        "has_org_section": has_org,
        "has_evidence_section": has_evidence,
        "recipient_cols": recipient_cols,
    }


@login_required
def certificate_request_list(request):
    if not user_may_access_certificates_module(request.user):
        return HttpResponseForbidden("You don't have permission to access Certificates & Recognition.")
    qs = list(queryset_visible_to_user(request.user)[:250])
    can_create = user_may_create_certificate_request(request.user)
    return render(
        request,
        "certificates/request_list.html",
        {
            "requests": qs,
            "can_create": can_create,
        },
    )


@login_required
def certificate_create_start(request):
    if not user_may_create_certificate_request(request.user):
        return HttpResponseForbidden("Only HR users may create certificate requests.")
    return render(request, "certificates/create_start.html", {})


@login_required
def certificate_create_pick_category(request, cert_type_slug: str):
    if not user_may_create_certificate_request(request.user):
        return HttpResponseForbidden("Only HR users may create certificate requests.")
    cert_type = cert_type_value_from_slug(cert_type_slug)
    if not cert_type:
        raise Http404()
    entries = categories_for_certificate_type(cert_type)
    return render(
        request,
        "certificates/create_category.html",
        {
            "cert_type_slug": cert_type_slug,
            "certificate_type": cert_type,
            "categories": entries,
        },
    )


@login_required
def certificate_request_create(request, cert_type_slug: str, category_slug: str):
    if not user_may_create_certificate_request(request.user):
        return HttpResponseForbidden("Only HR users may create certificate requests.")

    cert_type = cert_type_value_from_slug(cert_type_slug)
    category_val = category_value_from_slug(category_slug)
    if not cert_type or not category_val or not validate_type_category_pair(cert_type, category_val):
        raise Http404()

    entry = get_category_entry(category_val)
    FormSetCls = get_certificate_recipient_formset_factory(category_val)

    if request.method == "POST":
        form = CertificateRequestScopedForm(
            request.POST,
            request.FILES,
            category_value=category_val,
            user=request.user,
        )
        if form.is_valid():
            parent = form.save(commit=False)
            parent.created_by = request.user
            unit_s, dept_s = org_snapshot_from_user(request.user)
            parent.unit_snapshot = unit_s
            parent.department_snapshot = dept_s
            parent.branch_snapshot = form.resolved_branch_snapshot()
            parent.status = CertificateRequest.Status.DRAFT
            parent.save()
            formset = FormSetCls(request.POST, request.FILES, instance=parent)
            if formset.is_valid():
                formset.save()
                log_certificate_action(
                    parent,
                    request.user,
                    "CREATED",
                    from_status="",
                    to_status=CertificateRequest.Status.DRAFT,
                )
                messages.success(request, "Draft saved.")
                return redirect("certificates:detail", pk=parent.pk)
            parent.delete()
            messages.error(request, "Please correct recipient errors.")

        formset = FormSetCls(request.POST, request.FILES)
        return render(
            request,
            "certificates/request_form.html",
            _request_form_template_context(
                form=form,
                formset=formset,
                certificate_request=None,
                is_edit=False,
                category_entry=entry,
                cert_type_slug=cert_type_slug,
            ),
        )

    form = CertificateRequestScopedForm(
        category_value=category_val,
        user=request.user,
        initial={
            "certificate_type": cert_type,
            "category": category_val,
        },
    )
    formset = FormSetCls()
    return render(
        request,
        "certificates/request_form.html",
        _request_form_template_context(
            form=form,
            formset=formset,
            certificate_request=None,
            is_edit=False,
            category_entry=entry,
            cert_type_slug=cert_type_slug,
        ),
    )


@login_required
def certificate_request_edit(request, pk: int):
    cert_req = get_object_or_404(CertificateRequest.objects.prefetch_related("recipients"), pk=pk)
    if not user_can_edit_certificate_request(request.user, cert_req):
        return HttpResponseForbidden("You can't edit this request.")

    category_val = cert_req.category
    if not category_val:
        messages.error(request, "This request has no certificate category.")
        return redirect("certificates:detail", pk=cert_req.pk)
    try:
        entry = get_category_entry(category_val)
    except KeyError:
        messages.error(request, "This certificate category is not available for editing.")
        return redirect("certificates:detail", pk=cert_req.pk)

    FormSetCls = get_certificate_recipient_formset_factory(category_val)

    if request.method == "POST":
        form = CertificateRequestScopedForm(
            request.POST,
            request.FILES,
            instance=cert_req,
            category_value=category_val,
            user=request.user,
        )
        if form.is_valid():
            parent = form.save(commit=False)
            unit_s, dept_s = org_snapshot_from_user(request.user)
            parent.unit_snapshot = unit_s
            parent.department_snapshot = dept_s
            parent.branch_snapshot = cert_req.branch_snapshot
            parent.save()
            formset = FormSetCls(request.POST, request.FILES, instance=parent)
            if formset.is_valid():
                formset.save()
                messages.success(request, "Changes saved.")
                return redirect("certificates:detail", pk=cert_req.pk)
            messages.error(request, "Please correct recipient errors.")
            return render(
                request,
                "certificates/request_form.html",
                _request_form_template_context(
                    form=form,
                    formset=formset,
                    certificate_request=cert_req,
                    is_edit=True,
                    category_entry=entry,
                    cert_type_slug=None,
                ),
            )

        formset = FormSetCls(request.POST, request.FILES, instance=cert_req)
        return render(
            request,
            "certificates/request_form.html",
            _request_form_template_context(
                form=form,
                formset=formset,
                certificate_request=cert_req,
                is_edit=True,
                category_entry=entry,
                cert_type_slug=None,
            ),
        )

    form = CertificateRequestScopedForm(
        instance=cert_req,
        category_value=category_val,
        user=request.user,
    )
    formset = FormSetCls(instance=cert_req)
    return render(
        request,
        "certificates/request_form.html",
        _request_form_template_context(
            form=form,
            formset=formset,
            certificate_request=cert_req,
            is_edit=True,
            category_entry=entry,
            cert_type_slug=None,
        ),
    )


@login_required
def certificate_request_detail(request, pk: int):
    cert_req = get_object_or_404(
        CertificateRequest.objects.select_related(
            "created_by",
            "hou_reviewer",
            "hod_reviewer",
        ).prefetch_related("recipients"),
        pk=pk,
    )
    if not user_can_view_certificate_request(request.user, cert_req):
        return HttpResponseForbidden("You can't view this request.")

    show_hou_review = user_can_hou_review_certificate(request.user, cert_req)
    show_hod_review = user_can_hod_review_certificate(request.user, cert_req)
    hou_active_saved_signature = (
        get_active_saved_signature(request.user) if show_hou_review else None
    )
    hod_active_saved_signature = (
        get_active_saved_signature(request.user) if show_hod_review else None
    )
    ctx = {
        "certificate_request": cert_req,
        "can_edit": user_can_edit_certificate_request(request.user, cert_req),
        "can_submit": user_can_submit_certificate_request(request.user, cert_req),
        "show_hou_review": show_hou_review,
        "show_hod_review": show_hod_review,
        "hou_active_saved_signature": hou_active_saved_signature,
        "hou_has_active_saved_signature": hou_active_saved_signature is not None,
        "hod_active_saved_signature": hod_active_saved_signature,
        "hod_has_active_saved_signature": hod_active_saved_signature is not None,
        "can_preview_docx": user_can_certificate_preview_docx(request.user, cert_req),
        "can_final_docx": user_can_certificate_final_docx(request.user, cert_req),
        "has_preview_docx": bool(cert_req.preview_docx),
        "has_final_docx": bool(cert_req.final_docx),
        "certificate_template_unavailable": not certificate_template_available_for_request(
            cert_req
        ),
    }
    ctx.update(_certificate_detail_extra_context(cert_req))
    return render(request, "certificates/request_detail.html", ctx)


@login_required
@require_POST
def certificate_request_submit(request, pk: int):
    cert_req = get_object_or_404(CertificateRequest, pk=pk)
    if not user_can_submit_certificate_request(request.user, cert_req):
        return HttpResponseForbidden("You can't submit this request.")

    ok, errs = validate_ready_to_submit(cert_req)
    if not ok:
        for err in errs:
            messages.error(request, err)
        return redirect("certificates:detail", pk=cert_req.pk)

    try:
        submit_request_to_hou(cert_req, request.user)
    except CertificateTransitionError as e:
        messages.error(request, str(e))
        return redirect("certificates:detail", pk=cert_req.pk)

    messages.success(request, "Request submitted to Head of Unit.")
    return redirect("certificates:detail", pk=cert_req.pk)


def _review_superuser_flag(request) -> bool:
    return bool(request.user.is_superuser)


@login_required
@require_POST
def certificate_request_hou_approve(request, pk: int):
    cert_req = get_object_or_404(CertificateRequest, pk=pk)
    if not user_can_hou_review_certificate(request.user, cert_req):
        return HttpResponseForbidden("You can't perform this Head of Unit action.")
    try:
        hou_approve(cert_req, request.user, superuser_override=_review_superuser_flag(request))
    except CertificateTransitionError as e:
        messages.error(request, str(e))
        return redirect("certificates:detail", pk=cert_req.pk)
    messages.success(request, "Approved at unit level. Pending Head of Department.")
    return redirect("certificates:detail", pk=cert_req.pk)


@login_required
@require_POST
def certificate_request_hou_return(request, pk: int):
    cert_req = get_object_or_404(CertificateRequest, pk=pk)
    if not user_can_hou_review_certificate(request.user, cert_req):
        return HttpResponseForbidden("You can't perform this Head of Unit action.")
    remarks = (request.POST.get("remarks") or "").strip()
    try:
        hou_return(
            cert_req,
            request.user,
            remarks,
            superuser_override=_review_superuser_flag(request),
        )
    except CertificateTransitionError as e:
        messages.error(request, str(e))
        return redirect("certificates:detail", pk=cert_req.pk)
    messages.success(request, "Request returned to the requester.")
    return redirect("certificates:detail", pk=cert_req.pk)


@login_required
@require_POST
def certificate_request_hod_approve(request, pk: int):
    cert_req = get_object_or_404(CertificateRequest, pk=pk)
    if not user_can_hod_review_certificate(request.user, cert_req):
        return HttpResponseForbidden("You can't perform this Head of Department action.")
    try:
        hod_approve(cert_req, request.user, superuser_override=_review_superuser_flag(request))
    except CertificateTransitionError as e:
        messages.error(request, str(e))
        return redirect("certificates:detail", pk=cert_req.pk)
    messages.success(request, "Request completed.")
    return redirect("certificates:detail", pk=cert_req.pk)


@login_required
@require_POST
def certificate_request_hod_return(request, pk: int):
    cert_req = get_object_or_404(CertificateRequest, pk=pk)
    if not user_can_hod_review_certificate(request.user, cert_req):
        return HttpResponseForbidden("You can't perform this Head of Department action.")
    remarks = (request.POST.get("remarks") or "").strip()
    try:
        hod_return(
            cert_req,
            request.user,
            remarks,
            superuser_override=_review_superuser_flag(request),
        )
    except CertificateTransitionError as e:
        messages.error(request, str(e))
        return redirect("certificates:detail", pk=cert_req.pk)
    messages.success(request, "Request returned to the requester.")
    return redirect("certificates:detail", pk=cert_req.pk)


def _audit_docx(actor, action: str, entity_id: int, **after):
    create_audit_log(
        actor,
        action,
        "CertificateRequest",
        entity_id,
        before=None,
        after=after or None,
    )


@login_required
@require_POST
def certificate_generate_preview_docx(request, pk: int):
    cert_req = get_object_or_404(CertificateRequest, pk=pk)
    if not user_can_certificate_preview_docx(request.user, cert_req):
        return HttpResponseForbidden("You can't generate a preview for this request.")
    # Central AuditLog: only on first persistent preview for this request (avoid noisy repeats).
    had_preview_before = bool(cert_req.preview_docx)
    try:
        data = render_certificate_docx_bytes(
            cert_req, acting_user=request.user, preview=True
        )
        save_generated_docx(
            cert_req,
            data=data,
            field_name="preview_docx",
            filename_suffix="preview",
        )
        cert_req.save(update_fields=["preview_docx", "updated_at"])
        log_certificate_action(
            cert_req,
            request.user,
            "PREVIEW_GENERATED",
            from_status=cert_req.status,
            to_status=cert_req.status,
        )
        if not had_preview_before:
            _audit_docx(
                request.user,
                "CERTIFICATE_DOCX_PREVIEW_GENERATED",
                cert_req.pk,
                preview_docx=cert_req.preview_docx.name,
            )
        messages.success(request, "Preview certificate generated.")
    except CertificateTemplateError as exc:
        logger.warning(
            "Certificate preview DOCX blocked (pk=%s): %s",
            cert_req.pk,
            exc.detail or exc.user_message,
        )
        messages.error(request, exc.user_message)
    except Exception as exc:
        logger.exception("Certificate preview DOCX failed (pk=%s)", cert_req.pk)
        messages.error(request, f"Could not generate preview: {exc}")
    return redirect("certificates:detail", pk=cert_req.pk)


@login_required
@require_GET
def certificate_download_preview_docx(request, pk: int):
    cert_req = get_object_or_404(CertificateRequest, pk=pk)
    if not user_can_certificate_preview_docx(request.user, cert_req):
        return HttpResponseForbidden("You can't download this preview.")
    if not cert_req.preview_docx:
        raise Http404("No preview file available. Generate a preview first.")
    log_certificate_action(
        cert_req,
        request.user,
        "PREVIEW_DOWNLOADED",
        from_status=cert_req.status,
        to_status=cert_req.status,
    )
    fn = f"{cert_req.reference_number or cert_req.pk}_preview.docx".replace(" ", "_")
    resp = FileResponse(
        cert_req.preview_docx.open("rb"),
        as_attachment=True,
        filename=fn,
    )
    resp["Content-Type"] = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return resp


@login_required
@require_POST
def certificate_generate_final_docx(request, pk: int):
    cert_req = get_object_or_404(CertificateRequest, pk=pk)
    if not user_can_certificate_final_docx(request.user, cert_req):
        return HttpResponseForbidden("You can't generate the final certificate for this request.")
    try:
        data = render_certificate_docx_bytes(
            cert_req, acting_user=request.user, preview=False
        )
        save_generated_docx(
            cert_req,
            data=data,
            field_name="final_docx",
            filename_suffix="final",
        )
        cert_req.save(update_fields=["final_docx", "updated_at"])
        log_certificate_action(
            cert_req,
            request.user,
            "FINAL_GENERATED",
            from_status=cert_req.status,
            to_status=cert_req.status,
        )
        _audit_docx(
            request.user,
            "CERTIFICATE_DOCX_FINAL_GENERATED",
            cert_req.pk,
            final_docx=cert_req.final_docx.name,
        )
        messages.success(request, "Final certificate document generated.")
    except CertificateTemplateError as exc:
        logger.warning(
            "Certificate final DOCX blocked (pk=%s): %s",
            cert_req.pk,
            exc.detail or exc.user_message,
        )
        messages.error(request, exc.user_message)
    except Exception as exc:
        logger.exception("Certificate final DOCX failed (pk=%s)", cert_req.pk)
        messages.error(request, f"Could not generate final document: {exc}")
    return redirect("certificates:detail", pk=cert_req.pk)


@login_required
@require_GET
def certificate_download_final_docx(request, pk: int):
    cert_req = get_object_or_404(CertificateRequest, pk=pk)
    if not user_can_certificate_final_docx(request.user, cert_req):
        return HttpResponseForbidden("You can't download this certificate.")
    if not cert_req.final_docx:
        raise Http404("No final file available. Generate the final certificate first.")
    log_certificate_action(
        cert_req,
        request.user,
        "FINAL_DOWNLOADED",
        from_status=cert_req.status,
        to_status=cert_req.status,
    )
    _audit_docx(
        request.user,
        "CERTIFICATE_DOCX_FINAL_DOWNLOADED",
        cert_req.pk,
        final_docx=cert_req.final_docx.name,
    )
    fn = f"{cert_req.reference_number or cert_req.pk}_final.docx".replace(" ", "_")
    resp = FileResponse(
        cert_req.final_docx.open("rb"),
        as_attachment=True,
        filename=fn,
    )
    resp["Content-Type"] = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return resp
