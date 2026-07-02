from django.contrib.auth import get_user_model
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from .forms import (
    EjadaAssignReviewerForm,
    EjadaCycleArchiveForm,
    EjadaCycleForm,
    EjadaCycleLockForm,
    EjadaEvidenceLinkForm,
    EjadaEvidenceUploadForm,
    EjadaHouStaffPlanDecisionForm,
    EjadaReviewerAssessmentForm,
)
from .models import EjadaCycle, EjadaKeyResult, EjadaStaffPlan
from . import permissions as perm
from .scope import visible_cycles_for_user, cycle_scope_subtitle
from .term_helpers import current_ejada_cycle_available, resolve_current_ejada_cycle_config
from .services import (
    confirmation_services,
    cycle_closure_services,
    cycle_services,
    dashboard_services,
    evidence_services,
    plan_services,
    review_services,
    scoring_services,
    hou_decision_services,
    workspace_services,
)


def _guard_manage(user):
    if not perm.user_may_manage_ejada_cycles(user):
        raise PermissionDenied("You do not have permission to manage Ejada cycles.")


def _visible_cycles(user):
    return visible_cycles_for_user(user)


@login_required
def cycle_list(request):
    _guard_manage(request.user)
    cycles = _visible_cycles(request.user)
    current_config = resolve_current_ejada_cycle_config()
    return render(
        request,
        "ejada/cycle_list.html",
        {
            "cycles": cycles,
            "can_create": perm.user_may_manage_ejada_cycles(request.user),
            "can_start_current": current_ejada_cycle_available(),
            "current_cycle_config": current_config,
        },
    )


@login_required
@require_POST
def cycle_start_current(request):
    _guard_manage(request.user)
    result = cycle_services.start_current_ejada_cycle(user=request.user)
    if not result.ok:
        messages.error(request, result.error_message)
        return redirect("ejada:cycle_list")
    if result.already_exists:
        messages.info(
            request,
            f"A cycle already exists for this term: {result.cycle.display_title}.",
        )
    else:
        messages.success(request, f"Ejada cycle started: {result.cycle.display_title}.")
    return redirect("ejada:cycle_detail", pk=result.cycle.pk)


@login_required
@require_http_methods(["GET", "POST"])
def cycle_create(request):
    _guard_manage(request.user)
    profile = getattr(request.user, "staff_profile", None)
    initial = {}
    if profile:
        initial = {
            "unit": profile.unit or "",
            "branch": profile.branch or "",
        }
    if request.method == "POST":
        form = EjadaCycleForm(request.POST, user=request.user, initial=initial)
        if form.is_valid():
            try:
                cycle = cycle_services.create_ejada_cycle(user=request.user, form=form)
                messages.success(request, "Ejada cycle created as draft.")
                return redirect("ejada:cycle_detail", pk=cycle.pk)
            except IntegrityError:
                messages.error(
                    request,
                    "A cycle already exists for this unit, branch, academic year, and semester.",
                )
    else:
        form = EjadaCycleForm(initial=initial, user=request.user)
    return render(
        request,
        "ejada/cycle_create.html",
        {"form": form, "is_manual_fallback": True},
    )


@login_required
def cycle_detail(request, pk: int):
    cycle = get_object_or_404(
        EjadaCycle.objects.select_related("created_by", "locked_by", "archived_by"),
        pk=pk,
    )
    if not perm.user_may_view_ejada_cycle(request.user, cycle):
        raise PermissionDenied("You do not have permission to view this Ejada cycle.")
    scoring_services.refresh_cycle_hou_readiness(cycle, actor=request.user)
    dashboard_ctx = dashboard_services.build_cycle_dashboard_context(cycle)
    lock_assessment = dashboard_ctx.get("lock_assessment", {})
    return render(
        request,
        "ejada/cycle_detail.html",
        {
            "cycle": cycle,
            "can_issue_objectives": perm.user_may_issue_ejada_objectives(request.user, cycle),
            "can_lock_cycle": perm.user_may_lock_ejada_cycle(request.user, cycle)
            and lock_assessment.get("eligible"),
            "can_archive_cycle": perm.user_may_archive_ejada_cycle(request.user, cycle),
            "lock_form": EjadaCycleLockForm(),
            "archive_form": EjadaCycleArchiveForm(),
            **dashboard_ctx,
        },
    )


@login_required
@require_POST
def cycle_issue_objectives(request, pk: int):
    cycle = get_object_or_404(EjadaCycle, pk=pk)
    if not perm.user_may_post_issue_ejada_objectives(request.user, cycle):
        raise PermissionDenied("You do not have permission to issue objectives for this cycle.")

    try:
        result = plan_services.issue_objectives_for_cycle(cycle=cycle, actor=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("ejada:cycle_detail", pk=cycle.pk)

    if result.already_issued:
        messages.warning(request, "Objectives were already issued for this cycle.")
        return redirect("ejada:cycle_detail", pk=cycle.pk)

    if result.created_count:
        messages.success(
            request,
            f"Objectives issued to {result.created_count} staff member"
            f"{'s' if result.created_count != 1 else ''}.",
        )
    else:
        messages.warning(request, "No staff plans were created.")

    if result.skipped:
        skipped_names = ", ".join(f"{item.name} ({item.reason})" for item in result.skipped[:5])
        extra = len(result.skipped) - 5
        suffix = f" (+{extra} more)" if extra > 0 else ""
        messages.warning(
            request,
            f"Skipped {len(result.skipped)} staff: {skipped_names}{suffix}.",
        )

    if result.tasks_skipped_no_user:
        names = ", ".join(item.name for item in result.tasks_skipped_no_user[:5])
        messages.warning(
            request,
            f"Could not create confirmation tasks for {len(result.tasks_skipped_no_user)} "
            f"staff without linked user accounts: {names}.",
        )

    return redirect("ejada:cycle_detail", pk=cycle.pk)


@login_required
@require_POST
def cycle_lock(request, pk: int):
    cycle = get_object_or_404(EjadaCycle, pk=pk)
    if not perm.user_may_lock_ejada_cycle(request.user, cycle):
        raise PermissionDenied("You do not have permission to lock this Ejada cycle.")

    try:
        cycle_closure_services.lock_ejada_cycle(
            cycle=cycle,
            actor=request.user,
            closure_remarks=(request.POST.get("closure_remarks") or "").strip(),
        )
    except cycle_closure_services.CycleClosureError as exc:
        messages.error(request, exc.message)
        return redirect("ejada:cycle_detail", pk=cycle.pk)

    messages.success(request, "Ejada cycle locked. All staff plans remain approved and read-only.")
    return redirect("ejada:cycle_detail", pk=cycle.pk)


@login_required
@require_POST
def cycle_archive(request, pk: int):
    cycle = get_object_or_404(EjadaCycle, pk=pk)
    if not perm.user_may_archive_ejada_cycle(request.user, cycle):
        raise PermissionDenied("You do not have permission to archive this Ejada cycle.")

    try:
        cycle_closure_services.archive_ejada_cycle(
            cycle=cycle,
            actor=request.user,
            archive_remarks=(request.POST.get("archive_remarks") or "").strip(),
        )
    except cycle_closure_services.CycleClosureError as exc:
        messages.error(request, exc.message)
        return redirect("ejada:cycle_detail", pk=cycle.pk)

    messages.success(request, "Ejada cycle archived.")
    return redirect("ejada:cycle_detail", pk=cycle.pk)


@login_required
def my_plan_list(request):
    plans = list(workspace_services.staff_plans_queryset_for_user(request.user))
    if not plans and not perm.user_may_manage_ejada_cycles(request.user):
        raise PermissionDenied("You do not have any Ejada plans to view.")
    current_plans, previous_plans = workspace_services.partition_staff_plans(plans)
    return render(
        request,
        "ejada/my_plan_list.html",
        {
            "current_plans": current_plans,
            "previous_plans": previous_plans,
            "can_manage_cycles": perm.user_may_manage_ejada_cycles(request.user),
            "show_ejada_reviewer_nav": perm.user_has_ejada_reviewer_work(request.user),
        },
    )


def _get_staff_plan_or_403(user, plan_id: int) -> EjadaStaffPlan:
    plan = get_object_or_404(
        EjadaStaffPlan.objects.select_related(
            "cycle", "role_template", "staff_profile", "staff_profile__user", "cycle__workflow"
        ),
        pk=plan_id,
    )
    if not perm.user_may_view_staff_plan(user, plan):
        raise PermissionDenied("You do not have permission to view this Ejada plan.")
    return plan


def _get_key_result_or_403(user, plan_id: int, kr_id: int) -> tuple[EjadaStaffPlan, EjadaKeyResult]:
    plan = _get_staff_plan_or_403(user, plan_id)
    kr = get_object_or_404(
        EjadaKeyResult.objects.select_related("objective__staff_plan"),
        pk=kr_id,
        objective__staff_plan=plan,
    )
    return plan, kr


@login_required
def staff_plan_detail(request, plan_id: int):
    plan = _get_staff_plan_or_403(request.user, plan_id)
    viewer_is_manager = perm.user_may_manage_ejada_cycles(request.user) and not perm.user_owns_staff_plan(
        request.user, plan
    )
    show_review_scores = viewer_is_manager or perm.user_may_view_hou_staff_plan_review(request.user, plan)
    can_confirm = perm.user_may_confirm_staff_plan(request.user, plan)
    can_manage_evidence = perm.user_may_manage_plan_evidence(request.user, plan)
    workspace_ctx = workspace_services.build_staff_plan_workspace_context(
        plan,
        can_confirm=can_confirm,
        can_manage_evidence=can_manage_evidence,
        viewer_is_manager=viewer_is_manager,
        show_review_scores=show_review_scores,
    )
    awaiting_assignment = []
    eligible_reviewers = []
    if viewer_is_manager:
        awaiting_assignment = review_services.awaiting_assignment_rows_for_plan(plan)
        eligible_reviewers = review_services.eligible_reviewer_options_for_plan(plan)
    return render(
        request,
        "ejada/staff_plan_detail.html",
        {
            "plan": plan,
            "cycle": plan.cycle,
            "viewer_is_manager": viewer_is_manager,
            "show_review_scores": show_review_scores,
            "upload_form": EjadaEvidenceUploadForm(),
            "link_form": EjadaEvidenceLinkForm(),
            "awaiting_assignment_krs": awaiting_assignment,
            "eligible_reviewers": eligible_reviewers,
            **workspace_ctx,
        },
    )


@login_required
@require_POST
def staff_plan_confirm(request, plan_id: int):
    plan = _get_staff_plan_or_403(request.user, plan_id)
    if not perm.user_may_confirm_staff_plan(request.user, plan):
        raise PermissionDenied("You cannot confirm this Ejada plan.")

    selected_kr_ids = confirmation_services.parse_selected_kr_ids(request.POST)
    try:
        confirmation_services.confirm_staff_plan(
            plan=plan,
            actor=request.user,
            selected_kr_ids=selected_kr_ids,
        )
    except confirmation_services.ConfirmationError as exc:
        for message in exc.messages:
            messages.error(request, message)
        return redirect("ejada:staff_plan_detail", plan_id=plan.pk)

    messages.success(request, "Your Ejada objectives are confirmed.")
    return redirect("ejada:staff_plan_detail", plan_id=plan.pk)


@login_required
@require_POST
def staff_plan_kr_upload_evidence(request, plan_id: int, kr_id: int):
    plan, kr = _get_key_result_or_403(request.user, plan_id, kr_id)
    if not perm.user_may_upload_kr_evidence(request.user, kr):
        raise PermissionDenied("You cannot add evidence to this key result.")

    form = EjadaEvidenceUploadForm(request.POST, request.FILES)
    if not form.is_valid():
        for field, errors in form.errors.items():
            for error in errors:
                messages.error(request, f"{field}: {error}")
        return redirect("ejada:staff_plan_detail", plan_id=plan.pk)

    try:
        evidence_services.add_upload_evidence(
            kr=kr,
            actor=request.user,
            uploaded_file=form.cleaned_data["file"],
            title=form.cleaned_data["title"],
            description=form.cleaned_data.get("description") or "",
        )
    except evidence_services.EvidenceError as exc:
        messages.error(request, exc.message)
        return redirect("ejada:staff_plan_detail", plan_id=plan.pk)

    messages.success(request, "Evidence uploaded.")
    return redirect("ejada:staff_plan_detail", plan_id=plan.pk)


@login_required
@require_POST
def staff_plan_kr_add_link(request, plan_id: int, kr_id: int):
    plan, kr = _get_key_result_or_403(request.user, plan_id, kr_id)
    if not perm.user_may_upload_kr_evidence(request.user, kr):
        raise PermissionDenied("You cannot add evidence to this key result.")

    form = EjadaEvidenceLinkForm(request.POST)
    if not form.is_valid():
        for field, errors in form.errors.items():
            for error in errors:
                messages.error(request, f"{field}: {error}")
        return redirect("ejada:staff_plan_detail", plan_id=plan.pk)

    try:
        evidence_services.add_external_link_evidence(
            kr=kr,
            actor=request.user,
            title=form.cleaned_data["title"],
            external_url=form.cleaned_data["external_url"],
            description=form.cleaned_data.get("description") or "",
        )
    except evidence_services.EvidenceError as exc:
        messages.error(request, exc.message)
        return redirect("ejada:staff_plan_detail", plan_id=plan.pk)

    messages.success(request, "Evidence link added.")
    return redirect("ejada:staff_plan_detail", plan_id=plan.pk)


@login_required
@require_POST
def staff_plan_kr_submit(request, plan_id: int, kr_id: int):
    plan, kr = _get_key_result_or_403(request.user, plan_id, kr_id)
    if not perm.user_may_submit_kr_for_review(request.user, kr):
        raise PermissionDenied("You cannot submit this key result.")

    try:
        evidence_services.submit_key_result_for_review(kr=kr, actor=request.user)
    except evidence_services.EvidenceError as exc:
        messages.error(request, exc.message)
        return redirect("ejada:staff_plan_detail", plan_id=plan.pk)

    messages.success(request, "Key result submitted for review.")
    return redirect("ejada:staff_plan_detail", plan_id=plan.pk)


def _get_reviewer_kr_or_403(user, kr_id: int) -> EjadaKeyResult:
    kr = get_object_or_404(
        EjadaKeyResult.objects.select_related(
            "objective__staff_plan__staff_profile",
            "objective__staff_plan__cycle",
            "objective__staff_plan__role_template",
            "reviewer_user",
        ),
        pk=kr_id,
    )
    can_review = perm.user_may_review_kr(user, kr)
    can_override = perm.user_may_management_override_review(user, kr) and kr.status == EjadaKeyResult.STATUS_SUBMITTED
    if can_review or can_override:
        return kr
    if perm.user_may_view_kr_as_reviewer(user, kr) and kr.status in review_services.REVIEWER_ASSIGNED_STATUSES:
        return kr
    raise PermissionDenied("You do not have permission to review this key result.")


def _get_reviewer_staff_plan_or_403(user, plan_id: int) -> EjadaStaffPlan:
    plan = get_object_or_404(
        EjadaStaffPlan.objects.select_related(
            "cycle", "staff_profile", "role_template", "staff_profile__user"
        ),
        pk=plan_id,
    )
    if not perm.user_may_view_reviewer_staff_plan(user, plan):
        raise PermissionDenied("You do not have permission to view this reviewer workspace.")
    return plan


def _reviewer_kr_post_redirect(request, kr: EjadaKeyResult):
    plan = kr.objective.staff_plan
    if perm.user_may_view_reviewer_staff_plan(request.user, plan):
        url = reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": plan.pk})
        return redirect(f"{url}?kr={kr.pk}")
    return redirect("ejada:reviewer_list")


def _handle_reviewer_kr_post(request, kr: EjadaKeyResult) -> redirect:
    can_review = perm.user_may_review_kr(request.user, kr)
    can_override = perm.user_may_management_override_review(request.user, kr) and not can_review
    action = (request.POST.get("action") or "").strip()

    if action == "mark_reviewed":
        if not can_review and not (can_override and request.POST.get("management_override") == "1"):
            raise PermissionDenied("You cannot record this assessment.")
        form = EjadaReviewerAssessmentForm(request.POST)
        if not form.is_valid():
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field}: {error}")
            return _reviewer_kr_post_redirect(request, kr)
        try:
            review_services.mark_key_result_reviewed(
                kr=kr,
                actor=request.user,
                performance_level=int(form.cleaned_data["performance_level"]),
                reviewer_remarks=form.cleaned_data.get("reviewer_remarks") or "",
                management_override=can_override,
            )
        except review_services.ReviewError as exc:
            messages.error(request, exc.message)
            return _reviewer_kr_post_redirect(request, kr)
        messages.success(request, "Assessment recorded.")
        return redirect("ejada:reviewer_list")

    if action == "return_to_staff":
        if not can_review and not (can_override and request.POST.get("management_override") == "1"):
            raise PermissionDenied("You cannot return this key result.")
        return_remarks = (request.POST.get("return_remarks") or "").strip()
        try:
            review_services.return_key_result_to_staff(
                kr=kr,
                actor=request.user,
                return_remarks=return_remarks,
                management_override=can_override,
            )
        except review_services.ReviewError as exc:
            messages.error(request, exc.message)
            return _reviewer_kr_post_redirect(request, kr)
        messages.success(request, "Key result returned to staff.")
        return redirect("ejada:reviewer_list")

    messages.error(request, "Unknown action.")
    return _reviewer_kr_post_redirect(request, kr)


@login_required
def reviewer_list(request):
    rows = review_services.reviewer_staff_plan_groups_for_user(request.user)
    if not rows and not perm.user_has_ejada_reviewer_work(request.user):
        raise PermissionDenied("You do not have any Ejada review assignments.")
    return render(
        request,
        "ejada/reviewer_list.html",
        {
            "rows": rows,
            "show_my_ejada_nav": perm.user_has_ejada_staff_plans(request.user),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def reviewer_staff_plan(request, plan_id: int):
    plan = _get_reviewer_staff_plan_or_403(request.user, plan_id)
    highlight_kr_id = (request.GET.get("kr") or request.POST.get("kr_id") or "").strip()

    if request.method == "POST":
        kr_id = request.POST.get("kr_id")
        if not str(kr_id).isdigit():
            messages.error(request, "Missing key result.")
            return redirect("ejada:reviewer_staff_plan", plan_id=plan.pk)
        kr = get_object_or_404(
            EjadaKeyResult.objects.select_related("objective__staff_plan__cycle"),
            pk=int(kr_id),
            objective__staff_plan=plan,
        )
        can_review = perm.user_may_review_kr(request.user, kr)
        can_override = perm.user_may_management_override_review(request.user, kr) and not can_review
        if not can_review and not can_override:
            raise PermissionDenied("You cannot act on this key result.")
        return _handle_reviewer_kr_post(request, kr)

    ctx = review_services.build_reviewer_staff_plan_context(user=request.user, plan=plan)
    ctx["highlight_kr_id"] = int(highlight_kr_id) if highlight_kr_id.isdigit() else None
    ctx["scope_subtitle"] = cycle_scope_subtitle(plan.cycle)
    ctx["assessment_form"] = EjadaReviewerAssessmentForm()
    return render(request, "ejada/reviewer_staff_plan.html", ctx)


@login_required
@require_http_methods(["GET", "POST"])
def reviewer_detail(request, kr_id: int):
    kr = _get_reviewer_kr_or_403(request.user, kr_id)
    plan = kr.objective.staff_plan
    cycle = plan.cycle
    can_review = perm.user_may_review_kr(request.user, kr)
    can_override = perm.user_may_management_override_review(request.user, kr) and not can_review
    evidence_row = evidence_services.build_kr_workspace_row(
        kr,
        can_manage_evidence=False,
        viewer_is_manager=False,
        show_performance_scores=kr.status == EjadaKeyResult.STATUS_REVIEWED,
    )

    if request.method == "POST":
        return _handle_reviewer_kr_post(request, kr)

    staff_plan_url = None
    if perm.user_may_view_reviewer_staff_plan(request.user, plan):
        staff_plan_url = reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": plan.pk})

    return render(
        request,
        "ejada/reviewer_detail.html",
        {
            "kr": kr,
            "plan": plan,
            "cycle": cycle,
            "evidence_row": evidence_row,
            "assessment_form": EjadaReviewerAssessmentForm(),
            "can_review": can_review,
            "can_override": can_override,
            "staff_plan_url": staff_plan_url,
        },
    )


@login_required
@require_POST
def staff_plan_kr_assign_reviewer(request, plan_id: int, kr_id: int):
    plan, kr = _get_key_result_or_403(request.user, plan_id, kr_id)
    if not perm.user_may_assign_ejada_reviewer(request.user, kr):
        raise PermissionDenied("You cannot assign a reviewer for this key result.")

    form = EjadaAssignReviewerForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Select a reviewer.")
        return redirect("ejada:staff_plan_detail", plan_id=plan.pk)

    User = get_user_model()
    reviewer = get_object_or_404(User, pk=form.cleaned_data["reviewer_user_id"], is_active=True)
    eligible_ids = {profile.user_id for profile in review_services.eligible_reviewer_options_for_plan(plan)}
    if reviewer.pk not in eligible_ids:
        messages.error(request, "Selected reviewer is not eligible for this cycle.")
        return redirect("ejada:staff_plan_detail", plan_id=plan.pk)

    try:
        review_services.assign_reviewer_to_kr(
            kr=kr,
            reviewer_user=reviewer,
            actor=request.user,
            manual=True,
        )
    except review_services.ReviewError as exc:
        messages.error(request, exc.message)
        return redirect("ejada:staff_plan_detail", plan_id=plan.pk)

    messages.success(request, "Reviewer assigned.")
    return redirect("ejada:staff_plan_detail", plan_id=plan.pk)


@login_required
@require_http_methods(["GET", "POST"])
def hou_staff_plan_review(request, plan_id: int):
    plan = _get_staff_plan_or_403(request.user, plan_id)
    if not perm.user_may_view_hou_staff_plan_review(request.user, plan):
        raise PermissionDenied("You do not have permission to review this staff plan.")

    if request.method == "POST":
        if not perm.user_may_decide_hou_staff_plan(request.user, plan):
            raise PermissionDenied("You cannot record a decision on this staff plan.")
        action = (request.POST.get("action") or "").strip()
        if action == "approve":
            try:
                hou_decision_services.approve_staff_plan_by_hou(
                    plan=plan,
                    actor=request.user,
                    decision_remarks=(request.POST.get("decision_remarks") or "").strip(),
                )
            except hou_decision_services.HouDecisionError as exc:
                messages.error(request, exc.message)
                return redirect("ejada:hou_staff_plan_review", plan_id=plan.pk)
            messages.success(request, "Staff plan approved.")
            return redirect("ejada:cycle_detail", pk=plan.cycle_id)

        if action == "return_to_staff":
            return_remarks = (request.POST.get("return_remarks") or "").strip()
            try:
                hou_decision_services.return_staff_plan_by_hou(
                    plan=plan,
                    actor=request.user,
                    return_remarks=return_remarks,
                )
            except hou_decision_services.HouDecisionError as exc:
                messages.error(request, exc.message)
                return redirect("ejada:hou_staff_plan_review", plan_id=plan.pk)
            messages.success(request, "Staff plan returned for action.")
            return redirect("ejada:cycle_detail", pk=plan.cycle_id)

        if action == "return_to_reviewer":
            kr_id = request.POST.get("kr_id")
            if not str(kr_id).isdigit():
                messages.error(request, "Missing key result.")
                return redirect("ejada:hou_staff_plan_review", plan_id=plan.pk)
            kr = get_object_or_404(EjadaKeyResult, pk=int(kr_id), objective__staff_plan=plan)
            if not perm.user_may_return_kr_to_reviewer(request.user, kr):
                raise PermissionDenied("You cannot return this key result to the reviewer.")
            return_remarks = (request.POST.get("return_remarks") or "").strip()
            try:
                hou_decision_services.return_key_result_to_reviewer_by_hou(
                    plan=plan,
                    kr=kr,
                    actor=request.user,
                    return_remarks=return_remarks,
                )
            except hou_decision_services.HouDecisionError as exc:
                messages.error(request, exc.message)
                return redirect("ejada:hou_staff_plan_review", plan_id=plan.pk)
            messages.success(request, "Key result returned to reviewer.")
            return redirect("ejada:hou_staff_plan_review", plan_id=plan.pk)

        messages.error(request, "Unknown action.")
        return redirect("ejada:hou_staff_plan_review", plan_id=plan.pk)

    scoring_services.refresh_plan_hou_readiness(plan, actor=request.user)
    plan.refresh_from_db()
    review_ctx = scoring_services.build_hou_review_context(plan)
    can_decide = perm.user_may_decide_hou_staff_plan(request.user, plan)
    return render(
        request,
        "ejada/hou_staff_plan_review.html",
        {
            "plan": plan,
            "cycle": plan.cycle,
            "decision_form": EjadaHouStaffPlanDecisionForm(),
            "can_decide": can_decide,
            **review_ctx,
        },
    )
