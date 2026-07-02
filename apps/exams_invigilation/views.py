from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import InvigilationPdfUploadForm
from .models import InvigilationCycle, InvigilationStaffNameAlias, PdfExtractionIssue, PdfExtractionRun
from . import permissions as perm
from apps.exams_invigilation.contact_settings import user_may_access_contact_settings_management
from .scope import cycle_scope_subtitle, published_cycles_for_user, visible_cycles_for_user
from apps.exams_invigilation.services.staff_matching import BULK_CONFIRM_THRESHOLD
from apps.exams_invigilation.services import staff_alias_services
from .services import (
    cycle_delete_services,
    cycle_services,
    publish_services,
    query_services,
    staff_matching_review_services,
    upload_services,
)
from .services.staff_name_correction_report import export_staff_name_correction_report_csv
from .template_readiness import inspect_template_readiness


def _guard_module(user):
    if not perm.user_may_access_module(user):
        raise PermissionDenied("You do not have access to Exams & Invigilation Duties.")


def _guard_manage(user):
    if not perm.user_may_manage_invigilation_cycles(user):
        raise PermissionDenied("You do not have permission to manage invigilation cycles.")


def _get_cycle_or_403(user, pk: int) -> InvigilationCycle:
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if perm.user_may_manage_cycle(user, cycle):
        return cycle
    if cycle.is_published and perm.user_may_view_published_cycle(user, cycle):
        return cycle
    raise PermissionDenied("You do not have permission to view this invigilation cycle.")


@login_required
def module_home(request):
    _guard_module(request.user)
    published_cycles = published_cycles_for_user(request.user)
    return render(
        request,
        "exams_invigilation/home.html",
        {
            "published_cycles": published_cycles,
            "can_manage_cycles": perm.user_may_manage_invigilation_cycles(request.user),
            "has_my_duties": perm.user_has_my_duties(request.user),
            "can_manage_contact_settings": user_may_access_contact_settings_management(request.user),
        },
    )


@login_required
def my_duties(request):
    _guard_module(request.user)
    cycle_id = request.GET.get("cycle")
    selected_cycle = None
    if cycle_id:
        selected_cycle = get_object_or_404(InvigilationCycle, pk=cycle_id)
        if not perm.user_may_view_published_cycle(request.user, selected_cycle):
            raise PermissionDenied
    assignments = list(query_services.my_invigilation_assignments(request.user, cycle=selected_cycle))
    duty_items = query_services.my_invigilation_duty_items(request.user, cycle=selected_cycle)
    chart_duty_count = query_services.my_invigilation_chart_duty_count(request.user, cycle=selected_cycle)
    return render(
        request,
        "exams_invigilation/my_duties.html",
        {
            "assignments": assignments,
            "duty_items": duty_items,
            "chart_duty_count": chart_duty_count,
            "assignment_count": len(assignments),
            "display_status_labels": query_services.DISPLAY_STATUS_LABELS,
            "published_cycles": published_cycles_for_user(request.user),
            "selected_cycle": selected_cycle,
        },
    )


@login_required
def cycle_list(request):
    _guard_manage(request.user)
    return render(
        request,
        "exams_invigilation/cycle_list.html",
        {
            "cycles": visible_cycles_for_user(request.user),
            "can_create": perm.user_may_manage_invigilation_cycles(request.user),
        },
    )


@login_required
def cycle_create(request):
    _guard_manage(request.user)
    if request.method == "POST":
        exam_type = (request.POST.get("exam_type") or "").strip().upper()
        if exam_type not in {
            InvigilationCycle.EXAM_TYPE_MIDTERM,
            InvigilationCycle.EXAM_TYPE_FINAL,
        }:
            messages.error(request, "Select Midterm Exams or Final Exams.")
            return redirect("exams_invigilation:cycle_create")
        result = cycle_services.create_invigilation_cycle(user=request.user, exam_type=exam_type)
        if not result.ok:
            messages.error(request, result.error_message)
            return redirect("exams_invigilation:cycle_create")
        if result.created:
            messages.success(request, f"Invigilation cycle created: {result.cycle.display_title}.")
        else:
            messages.info(request, f"Opening existing cycle: {result.cycle.display_title}.")
        return redirect("exams_invigilation:cycle_detail", pk=result.cycle.pk)
    try:
        create_context = cycle_services.build_cycle_create_context(user=request.user)
        option_cards = cycle_services.build_cycle_create_cards(user=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("exams_invigilation:cycle_list")
    return render(
        request,
        "exams_invigilation/cycle_create.html",
        {
            "option_cards": option_cards,
            "scope_subtitle": create_context["scope_subtitle"],
        },
    )


@login_required
def cycle_detail(request, pk):
    cycle = _get_cycle_or_403(request.user, pk)
    can_manage = perm.user_may_manage_cycle(request.user, cycle)
    latest_run = cycle.extraction_runs.order_by("-run_number").first()
    upload_form = InvigilationPdfUploadForm() if can_manage and perm.cycle_is_mutable(cycle) else None
    template_report = inspect_template_readiness() if can_manage else None
    publish_readiness = staff_matching_review_services.compute_publish_readiness(cycle) if can_manage else None
    return render(
        request,
        "exams_invigilation/cycle_detail.html",
        {
            "cycle": cycle,
            "scope_subtitle": cycle_scope_subtitle(cycle),
            "latest_run": latest_run,
            "can_manage": can_manage,
            "can_upload": bool(upload_form),
            "upload_form": upload_form,
            "can_extract": can_manage and perm.cycle_is_mutable(cycle) and bool(cycle.source_pdf),
            "can_confirm": can_manage
            and latest_run
            and latest_run.status == PdfExtractionRun.STATUS_COMPLETED
            and latest_run.blocking_issue_count == 0
            and not cycle.extraction_confirmed_at,
            "can_publish": can_manage
            and cycle.extraction_confirmed_at
            and latest_run
            and latest_run.blocking_issue_count == 0
            and cycle.status not in {
                InvigilationCycle.STATUS_PUBLISHED,
                InvigilationCycle.STATUS_LOCKED,
                InvigilationCycle.STATUS_ARCHIVED,
            },
            "publish_readiness": publish_readiness,
            "can_discard": can_manage and perm.cycle_is_discardable(cycle),
            "template_report": template_report,
        },
    )


@login_required
@require_POST
def cycle_upload_pdf(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    form = InvigilationPdfUploadForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, "Choose a valid PDF file.")
        return redirect("exams_invigilation:cycle_detail", pk=cycle.pk)
    result = upload_services.upload_source_pdf(
        user=request.user,
        cycle=cycle,
        uploaded_file=form.cleaned_data["source_pdf"],
    )
    if not result.ok:
        messages.error(request, result.error_message)
    else:
        messages.success(request, "Official PDF uploaded.")
    return redirect("exams_invigilation:cycle_detail", pk=cycle.pk)


@login_required
@require_POST
def cycle_run_extraction(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    result = upload_services.run_pdf_extraction(user=request.user, cycle=cycle)
    if not result.ok:
        messages.error(request, result.error_message or "Extraction failed.")
    else:
        messages.success(
            request,
            f"Extraction completed with {result.run.row_count} exam rows and {result.run.blocking_issue_count} blocking issues.",
        )
        return redirect("exams_invigilation:extraction_review", pk=cycle.pk)
    return redirect("exams_invigilation:cycle_detail", pk=cycle.pk)


@login_required
def extraction_review(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    latest_run = cycle.extraction_runs.order_by("-run_number").first()
    issues = []
    preview_rows = []
    chart_summary = {}
    reconciliation_summary = {}
    chart_preview_rows = []
    chart_suggestions = []
    if latest_run:
        issues = list(latest_run.issues.all())
        preview_rows = latest_run.preview_json or []
        chart_summary = latest_run.chart_summary_json or {}
        reconciliation_summary = latest_run.reconciliation_summary_json or {}
        chart_suggestions = reconciliation_summary.get("chart_suggestions", [])
        chart_preview_rows = list(
            latest_run.chart_rows.prefetch_related("cells").order_by("serial_number")[:40]
        )
    publish_readiness = staff_matching_review_services.compute_publish_readiness(cycle)
    return render(
        request,
        "exams_invigilation/extraction_review.html",
        {
            "cycle": cycle,
            "latest_run": latest_run,
            "issues": issues,
            "preview_rows": preview_rows,
            "chart_summary": chart_summary,
            "reconciliation_summary": reconciliation_summary,
            "chart_suggestions": chart_suggestions,
            "chart_suggestions_count": len(chart_suggestions),
            "chart_preview_rows": chart_preview_rows,
            "blocking_issues": [i for i in issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING],
            "warning_issues": [i for i in issues if i.severity == PdfExtractionIssue.SEVERITY_WARNING],
            "info_issues": [i for i in issues if i.severity == PdfExtractionIssue.SEVERITY_INFO],
            "publish_readiness": publish_readiness,
            "can_confirm": latest_run
            and latest_run.status == PdfExtractionRun.STATUS_COMPLETED
            and latest_run.blocking_issue_count == 0
            and not cycle.extraction_confirmed_at,
        },
    )


@login_required
@require_POST
def cycle_confirm_extraction(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    ok, message = cycle_services.confirm_extraction(user=request.user, cycle=cycle)
    if not ok:
        messages.error(request, message)
    else:
        messages.success(request, "Extraction review confirmed. You may publish the cycle.")
    return redirect("exams_invigilation:cycle_detail", pk=cycle.pk)


@login_required
@require_POST
def cycle_publish(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    readiness = staff_matching_review_services.compute_publish_readiness(cycle)
    ok, message = publish_services.publish_cycle(
        user=request.user,
        cycle=cycle,
        staff_warning_count=readiness.unmatched_count,
    )
    if not ok:
        messages.error(request, message)
    else:
        if readiness.publish_warning:
            messages.warning(request, readiness.publish_warning)
        messages.success(request, "Invigilation cycle published. Staff can now view duties.")
    return redirect("exams_invigilation:cycle_detail", pk=cycle.pk)


@login_required
def staff_matching_review(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    review_result = staff_matching_review_services.build_staff_matching_review(cycle)
    bulk_preview = staff_matching_review_services.build_bulk_high_confidence_preview(cycle)
    publish_readiness = staff_matching_review_services.compute_publish_readiness(cycle)
    apply_aliases_result = request.session.pop("invig_apply_aliases_result", None)

    profile_search_normalized = (request.GET.get("profile_search_normalized") or "").strip()
    profile_search_q = (request.GET.get("profile_search_q") or "").strip()
    profile_search_results: list[dict] = []
    if profile_search_normalized and profile_search_q:
        profile_search_results = staff_matching_review_services.search_profiles_for_staff_match(
            cycle,
            query=profile_search_q,
        )

    return render(
        request,
        "exams_invigilation/staff_matching_review.html",
        {
            "cycle": cycle,
            "review_rows": review_result.normal_rows,
            "suppressed_fragment_rows": review_result.suppressed_fragment_rows,
            "bulk_preview": bulk_preview,
            "bulk_threshold": BULK_CONFIRM_THRESHOLD,
            "publish_readiness": publish_readiness,
            "apply_aliases_result": apply_aliases_result,
            "profile_search_normalized": profile_search_normalized,
            "profile_search_q": profile_search_q,
            "profile_search_results": profile_search_results,
        },
    )


@login_required
@require_POST
def staff_matching_confirm(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    normalized_name = (request.POST.get("normalized_name") or "").strip()
    staff_profile_id = request.POST.get("staff_profile_id")
    remarks = (request.POST.get("remarks") or "").strip()
    if not normalized_name or not staff_profile_id:
        messages.error(request, "Choose a staff profile to confirm the match.")
        return redirect("exams_invigilation:staff_matching_review", pk=cycle.pk)
    ok, message = staff_matching_review_services.confirm_staff_name_match(
        user=request.user,
        cycle=cycle,
        normalized_name=normalized_name,
        staff_profile_id=int(staff_profile_id),
        remarks=remarks,
        save_for_future=request.POST.get("save_for_future") == "on",
        via_profile_search=request.POST.get("via_profile_search") == "1",
    )
    if not ok:
        messages.error(request, message)
    else:
        messages.success(request, "Staff match confirmed and assignments updated.")
    return redirect("exams_invigilation:staff_matching_review", pk=cycle.pk)


@login_required
@require_POST
def staff_matching_unresolved(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    normalized_name = (request.POST.get("normalized_name") or "").strip()
    remarks = (request.POST.get("remarks") or "").strip()
    if not normalized_name:
        messages.error(request, "Missing staff name reference.")
        return redirect("exams_invigilation:staff_matching_review", pk=cycle.pk)
    ok, message = staff_matching_review_services.leave_staff_name_unresolved(
        user=request.user,
        cycle=cycle,
        normalized_name=normalized_name,
        remarks=remarks,
    )
    if not ok:
        messages.error(request, message)
    else:
        messages.success(request, "Staff name marked as unresolved with remark.")
    return redirect("exams_invigilation:staff_matching_review", pk=cycle.pk)


@login_required
@require_POST
def staff_matching_bulk_confirm(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    selected = request.POST.getlist("normalized_names")
    if not selected:
        messages.error(request, "Select at least one high-confidence match to confirm.")
        return redirect("exams_invigilation:staff_matching_review", pk=cycle.pk)
    result = staff_matching_review_services.bulk_confirm_staff_matches(
        user=request.user,
        cycle=cycle,
        normalized_names=selected,
        threshold=BULK_CONFIRM_THRESHOLD,
        save_aliases=request.POST.get("save_aliases") == "on",
        save_alias_names=request.POST.getlist("save_alias_names"),
    )
    if result.confirmed_count:
        messages.success(
            request,
            f"Confirmed {result.confirmed_count} high-confidence staff match(es).",
        )
    if result.skipped_count:
        messages.warning(request, f"Skipped {result.skipped_count} selection(s) that were no longer eligible.")
    if not result.confirmed_count and not result.skipped_count:
        messages.error(request, "No matches were confirmed.")
    return redirect("exams_invigilation:staff_matching_review", pk=cycle.pk)


@login_required
def cycle_staff_name_correction_report(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    csv_text = export_staff_name_correction_report_csv(cycle)
    filename = f"invigilation_staff_name_corrections_cycle_{cycle.pk}.csv"
    response = HttpResponse(csv_text, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
@require_POST
def staff_matching_apply_aliases(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    result = staff_alias_services.apply_saved_aliases_to_cycle(user=request.user, cycle=cycle, auto_apply=False)
    request.session["invig_apply_aliases_result"] = staff_alias_services.serialize_apply_aliases_result(result)
    if result.aliases_applied:
        messages.success(request, f"Re-applied {result.aliases_applied} saved staff-name correction(s) to this cycle.")
    else:
        messages.info(request, "Re-apply saved corrections completed. See the summary below for details.")
    return redirect("exams_invigilation:staff_matching_review", pk=cycle.pk)


@login_required
def staff_alias_list(request):
    _guard_manage(request.user)
    status_filter = (request.GET.get("status") or "").strip().upper()
    aliases = staff_alias_services.visible_aliases_for_user(request.user)
    if status_filter in {
        InvigilationStaffNameAlias.STATUS_ACTIVE,
        InvigilationStaffNameAlias.STATUS_DISABLED,
        InvigilationStaffNameAlias.STATUS_CONFLICTED,
    }:
        aliases = [alias for alias in aliases if alias.status == status_filter]
    return render(
        request,
        "exams_invigilation/staff_alias_list.html",
        {
            "aliases": aliases,
            "status_filter": status_filter,
        },
    )


def _get_alias_or_403(user, pk: int) -> InvigilationStaffNameAlias:
    alias = get_object_or_404(InvigilationStaffNameAlias, pk=pk)
    if not staff_alias_services.user_may_manage_alias(user, alias):
        raise PermissionDenied
    return alias


@login_required
@require_POST
def staff_alias_disable(request, pk):
    alias = _get_alias_or_403(request.user, pk)
    notes = (request.POST.get("notes") or "").strip()
    staff_alias_services.disable_alias(user=request.user, alias=alias, notes=notes)
    messages.success(request, f"Disabled staff-name correction for “{alias.raw_name}”.")
    return redirect("exams_invigilation:staff_alias_list")


@login_required
@require_POST
def staff_alias_enable(request, pk):
    alias = _get_alias_or_403(request.user, pk)
    ok, message = staff_alias_services.enable_alias(user=request.user, alias=alias)
    if not ok:
        messages.error(request, message)
    else:
        messages.success(request, f"Re-enabled staff-name correction for “{alias.raw_name}”.")
    return redirect("exams_invigilation:staff_alias_list")


@login_required
@require_POST
def staff_alias_resolve_conflicted(request, pk):
    alias = _get_alias_or_403(request.user, pk)
    if alias.status != InvigilationStaffNameAlias.STATUS_CONFLICTED:
        messages.error(request, "Only conflicted staff-name corrections can be marked as reviewed.")
        return redirect("exams_invigilation:staff_alias_list")
    notes = (request.POST.get("notes") or "").strip()
    staff_alias_services.resolve_conflicted_alias(user=request.user, alias=alias, notes=notes)
    messages.success(request, f"Marked conflicted staff-name correction for “{alias.raw_name}” as reviewed and disabled.")
    return redirect("exams_invigilation:staff_alias_list")


@login_required
@require_POST
def staff_alias_update_notes(request, pk):
    alias = _get_alias_or_403(request.user, pk)
    notes = (request.POST.get("notes") or "").strip()
    staff_alias_services.update_alias_notes(user=request.user, alias=alias, notes=notes)
    messages.success(request, "Staff-name correction notes updated.")
    return redirect("exams_invigilation:staff_alias_list")


@login_required
def cycle_discard_confirm(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    if not perm.cycle_is_discardable(cycle):
        messages.error(request, "Extracted data cannot be discarded for this cycle.")
        return redirect("exams_invigilation:cycle_detail", pk=cycle.pk)
    return render(
        request,
        "exams_invigilation/cycle_discard_confirm.html",
        {"cycle": cycle},
    )


@login_required
@require_POST
def cycle_discard(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    ok, message = cycle_services.discard_draft_cycle(user=request.user, cycle=cycle)
    if not ok:
        messages.error(request, message)
    else:
        messages.success(request, "Extracted data discarded. Saved staff-name corrections were kept.")
    return redirect("exams_invigilation:cycle_detail", pk=cycle.pk)


@login_required
def cycle_delete_confirm(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    return render(
        request,
        "exams_invigilation/cycle_delete_confirm.html",
        {
            "cycle": cycle,
            "requires_strong_confirm": cycle.is_published,
        },
    )


@login_required
@require_POST
def cycle_delete(request, pk):
    cycle = get_object_or_404(InvigilationCycle, pk=pk)
    if not perm.user_may_manage_cycle(request.user, cycle):
        raise PermissionDenied
    if cycle.is_published and request.POST.get("confirm_published") != "yes":
        messages.error(
            request,
            "Confirm that published duties will be removed for staff before deleting this cycle.",
        )
        return redirect("exams_invigilation:cycle_delete_confirm", pk=cycle.pk)
    reason = (request.POST.get("reason") or "").strip()
    result = cycle_delete_services.delete_invigilation_cycle(
        user=request.user,
        cycle=cycle,
        reason=reason,
    )
    if not result.ok:
        messages.error(request, result.message or "Could not delete this cycle.")
        return redirect("exams_invigilation:cycle_detail", pk=cycle.pk)
    messages.success(
        request,
        "Cycle deleted. Saved staff-name corrections and staff profiles were kept.",
    )
    return redirect("exams_invigilation:cycle_list")


@login_required
def duties_by_datetime(request, pk):
    cycle = _get_cycle_or_403(request.user, pk)
    if not cycle.is_published:
        raise PermissionDenied("Duty views are available after the cycle is published.")
    groups = query_services.duties_grouped_by_datetime(cycle)
    return render(
        request,
        "exams_invigilation/duties_by_datetime.html",
        {"cycle": cycle, "groups": groups},
    )


@login_required
def duties_by_staff(request, pk):
    cycle = _get_cycle_or_403(request.user, pk)
    if not cycle.is_published:
        raise PermissionDenied("Duty views are available after the cycle is published.")
    groups = query_services.duties_grouped_by_staff(cycle)
    return render(
        request,
        "exams_invigilation/duties_by_staff.html",
        {"cycle": cycle, "groups": groups},
    )


@login_required
def duties_by_course(request, pk):
    cycle = _get_cycle_or_403(request.user, pk)
    if not cycle.is_published:
        raise PermissionDenied("Duty views are available after the cycle is published.")
    groups = query_services.duties_grouped_by_course(cycle)
    return render(
        request,
        "exams_invigilation/duties_by_course.html",
        {"cycle": cycle, "groups": groups},
    )
