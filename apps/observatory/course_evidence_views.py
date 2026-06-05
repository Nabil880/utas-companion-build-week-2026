"""Course Evidence Hub views (Phase CEH-1)."""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.observatory.services.course_evidence_hub import (
    audit_payload_for_download,
    build_course_evidence_zip,
    course_evidence_list_url,
    get_cdp_pack_for_scope,
    list_course_evidence_groups,
)
from apps.observatory.services.scope_constellation import (
    build_observatory_scope_constellation,
    merged_scope_params_from_request,
    observatory_overview_allowed,
    observatory_scope_query_for_poll,
)
from apps.workflows.models import AuditLog


def _scope_from_request(request):
    scope_params = merged_scope_params_from_request(request)
    constellation = build_observatory_scope_constellation(
        request.user,
        scope_params,
        emit_scope_redirect=(request.method == "GET"),
    )
    return scope_params, constellation


@login_required
@require_http_methods(["GET"])
def course_evidence_list(request):
    if not observatory_overview_allowed(request.user):
        return HttpResponseForbidden(
            "The Observatory is restricted to superusers and designated leadership roles."
        )
    scope_params, constellation = _scope_from_request(request)
    if constellation.scope_get_redirect:
        return redirect(constellation.scope_get_redirect)

    scope = constellation.active_scope
    groups = list_course_evidence_groups(scope, user=request.user)
    scope_q = observatory_scope_query_for_poll(scope_params)

    return render(
        request,
        "observatory/course_evidence/list.html",
        {
            "page_title": "Course Evidence Hub",
            "term_groups": groups,
            "active_scope_label": scope.display_label,
            "active_scope_type": scope.scope_type,
            "observatory_scope_query_string": scope_q,
            "observatory_overview_url": (
                f"{reverse('observatory:overview')}?{scope_q}" if scope_q else reverse("observatory:overview")
            ),
            "pack_count": sum(len(g.packs) for g in groups),
        },
    )


@login_required
@require_http_methods(["GET"])
def course_evidence_detail(request, cdp_id: int):
    if not observatory_overview_allowed(request.user):
        return HttpResponseForbidden(
            "The Observatory is restricted to superusers and designated leadership roles."
        )
    scope_params, constellation = _scope_from_request(request)
    if constellation.scope_get_redirect:
        return redirect(constellation.scope_get_redirect)

    pack = get_cdp_pack_for_scope(request.user, cdp_id, constellation.active_scope)
    if pack is None:
        raise Http404()
    scope_q = observatory_scope_query_for_poll(scope_params)

    return render(
        request,
        "observatory/course_evidence/detail.html",
        {
            "page_title": "Course Evidence Pack",
            "pack": pack,
            "active_scope_label": constellation.active_scope.display_label,
            "observatory_scope_query_string": scope_q,
            "list_url": course_evidence_list_url(scope_params),
            "download_url": (
                f"{reverse('observatory:course_evidence_download', kwargs={'cdp_id': cdp_id})}"
                f"{'?' + scope_q if scope_q else ''}"
            ),
            "observatory_overview_url": (
                f"{reverse('observatory:overview')}?{scope_q}" if scope_q else reverse("observatory:overview")
            ),
        },
    )


@login_required
@require_http_methods(["GET"])
def course_evidence_download(request, cdp_id: int):
    if not observatory_overview_allowed(request.user):
        return HttpResponseForbidden(
            "The Observatory is restricted to superusers and designated leadership roles."
        )
    scope_params, constellation = _scope_from_request(request)
    if constellation.scope_get_redirect:
        return redirect(constellation.scope_get_redirect)

    scope = constellation.active_scope
    pack = get_cdp_pack_for_scope(request.user, cdp_id, scope)
    if pack is None:
        raise Http404()

    zip_bytes, manifest = build_course_evidence_zip(pack, user=request.user, scope=scope)
    AuditLog.objects.create(
        actor=request.user,
        action="COURSE_EVIDENCE_PACK_DOWNLOADED",
        entity_type="CDPDocument",
        entity_id=str(cdp_id),
        after=audit_payload_for_download(
            pack,
            manifest,
            scope=scope,
            user_id=request.user.pk,
        ),
    )
    from apps.observatory.services.course_evidence_hub import evidence_pack_zip_filename

    filename = evidence_pack_zip_filename(pack)
    response = HttpResponse(zip_bytes, content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
