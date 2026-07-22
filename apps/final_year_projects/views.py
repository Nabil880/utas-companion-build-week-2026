from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.http import Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.role_resolution import user_effective_role_in

from .audit import log_fyp
from .forms import (
    FYPTemplateForm,
    FYPProposalForm,
    HoUDecisionForm,
    PanelReviewForm,
    PanelReviewFormPhase3,
    build_draft_student_group_formset,
    HoUPackageReturnForm,
    SupervisorRequiredProposalCountForm,
    FYPStudentCorrectionRequestForm,
    FYPStudentCorrectionReasonForm,
    FYPCorrectionReviewNotesForm,
    build_student_correction_item_formset,
    FYPUnitCycleForm,
    FYPUnitCycleArchiveForm,
    FYPUnitCycleProposalDeadlineForm,
    FYPUnitCycleHouDeadlineForm,
    FYPUnitCyclePurgeForm,
    FYP_CYCLE_PURGE_CONFIRMATION_PHRASE,
    CoordinatorProposalDecisionForm,
    CoordinatorDecisionCorrectionForm,
    FYPAssessmentPlanItemForm,
    FYPAssessmentPlanItemEditForm,
    FYPProjectLogbookEntryForm,
)
from .models import (
    FYPAssessmentTaskPlan,
    FYPAssessmentTaskPlanItem,
    FYPAssessmentTaskPlanStatus,
    FYPCorrectionRequest,
    FYPCorrectionRequestStatus,
    FYPCorrectionRequestType,
    FYPPanelReview,
    FYPProjectLogbookEntry,
    FYPProjectLogbookEntryStatus,
    FYPProjectLogbookEntryAttendanceStatus,
    FYPProjectSupervisorAssessment,
    FYPProjectSupervisorAssessmentStatus,
    FYPProjectWorkspace,
    FYPTemplate,
    FYPTemplatePanelMember,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    FYPProposal,
    FYPProposalAIReviewStatus,
    FYPProposalStudent,
    FYPUnitCycle,
    ProjectCoordinatorLevel,
)
from . import correction_services
from . import cycle_services
from . import ai_review_services
from . import coordinator_review_services
from . import metrics as fyp_metrics
from . import proposals_display as fyp_proposals_display
from . import proposal_review_display as review_display
from . import cycle_dashboard
from . import specialization_dashboard as spec_dashboard
from . import workspace_display
from .home import build_cycle_home_rows, home_empty_message, _open_fyp_tasks_qs
from .scope import visible_templates_list, visible_templates_qs
from .guards import (
    require_fyp_advanced_workflow,
    require_fyp_supervisor_proposals,
    require_fyp_panel_review,
    require_fyp_proposal_revision,
    require_fyp_student_assignment,
    require_fyp_hou_approval,
)
from . import permissions as perm
from . import services
from . import title_bank_services
from .view_helpers import _get_scoped_workspace, _guard_entry

User = get_user_model()


def _manageable_supervisor_levels(user, template):
    return [lv for lv in ProjectCoordinatorLevel.values if perm.user_may_assign_supervisor_at_level(user, template, lv)]


def _supervisor_level_rows(template, manageable_levels):
    coordinator_by_level = {c.level: c.user for c in template.project_coordinators.all()}
    assignments_by_level = {lv: [] for lv in ProjectCoordinatorLevel.values}
    for assignment in template.supervisor_assignments.all():
        assignments_by_level.setdefault(assignment.level, []).append(assignment)
    return [
        {
            "value": value,
            "label": label,
            "coordinator": coordinator_by_level.get(value),
            "assignments": assignments_by_level.get(value, []),
            "can_manage": value in manageable_levels,
        }
        for value, label in ProjectCoordinatorLevel.choices
    ]


def _visible_templates(user):
    return visible_templates_list(user)


def _staff_for_fyp_setup(user):
    qs = User.objects.filter(staff_profile__isnull=False).select_related("staff_profile")
    if not user.is_superuser:
        profile = getattr(user, "staff_profile", None)
        if profile:
            if profile.branch:
                qs = qs.filter(staff_profile__branch=profile.branch)
            if profile.unit:
                qs = qs.filter(staff_profile__unit=profile.unit)
    return qs.order_by("staff_profile__name", "email")[:800]


def _get_scoped_cycle_template(request, cycle_pk: int, template_pk: int):
    cycle = get_object_or_404(FYPUnitCycle, pk=cycle_pk)
    if not perm.user_may_view_unit_cycle(request.user, cycle):
        return None, None, HttpResponseForbidden("You cannot view this cycle.")
    template = get_object_or_404(FYPTemplate, pk=template_pk, unit_cycle_id=cycle.pk)
    if template.unit != cycle.unit or template.branch != cycle.branch:
        raise Http404("Specialization record not found in this cycle.")
    if not perm.user_may_view_template(request.user, template):
        return None, None, HttpResponseForbidden("You cannot view this specialization.")
    return cycle, template, None


def _redirect_proposal_detail(*, proposal: FYPProposal, cycle: FYPUnitCycle | None = None):
    template = proposal.assignment.template
    cycle = cycle or template.unit_cycle
    if cycle:
        return redirect(
            "final_year_projects:specialization_proposal_detail",
            cycle_pk=cycle.pk,
            template_pk=template.pk,
            proposal_pk=proposal.pk,
        )
    return redirect("final_year_projects:detail", pk=template.pk)


def _hou_package_action_redirect(request, template: FYPTemplate):
    from django.utils.http import url_has_allowed_host_and_scheme

    next_url = (request.POST.get("next") or request.GET.get("next") or "").strip()
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        return redirect(next_url)
    cycle = template.unit_cycle
    if cycle:
        return redirect(
            "final_year_projects:specialization_proposals",
            cycle_pk=cycle.pk,
            template_pk=template.pk,
        )
    return redirect("final_year_projects:detail", pk=template.pk)


def _get_scoped_proposal(request, proposal_pk: int):
    proposal = get_object_or_404(
        FYPProposal.objects.select_related("assignment__template", "assignment__template__unit_cycle"),
        pk=proposal_pk,
    )
    template = proposal.assignment.template
    if not perm.user_may_view_template(request.user, template):
        return None, HttpResponseForbidden("You cannot view this proposal.")
    if not perm.user_may_view_proposal(request.user, proposal):
        return None, HttpResponseForbidden("You cannot view this proposal.")
    return proposal, None


def _maybe_auto_lock(template: FYPTemplate):
    if not getattr(settings, "FYP_ENABLE_ADVANCED_WORKFLOW", False):
        return
    if template.status != FYPTemplate.STATUS_OPEN or not template.hou_review_deadline:
        return
    if timezone.now().date() <= template.hou_review_deadline:
        return
    services.lock_template(template=template, user=template.created_by, reason="HoU review deadline passed")


@login_required
def fyp_home(request):
    _guard_entry(request.user)
    cycle_rows = build_cycle_home_rows(request.user)
    return render(
        request,
        "final_year_projects/home.html",
        {
            "cycle_rows": cycle_rows,
            "can_create_cycle": perm.user_may_create_unit_cycle(request.user),
            "can_browse_previous_projects": perm.user_may_browse_previous_completed_fyp_projects(
                request.user
            ),
            "previous_projects_url": reverse("final_year_projects:previous_completed_projects"),
            "empty_message": home_empty_message(request.user, cycle_rows),
            "pending_task_count": _open_fyp_tasks_qs(request.user).count(),
        },
    )


@login_required
@require_http_methods(["GET"])
def fyp_previous_completed_projects(request):
    _guard_entry(request.user)
    if not perm.user_may_browse_previous_completed_fyp_projects(request.user):
        return HttpResponseForbidden("You do not have access to previous completed FYP projects.")
    filters = {
        "academic_year": (request.GET.get("academic_year") or "").strip(),
        "semester": (request.GET.get("semester") or "").strip(),
        "specialization": (request.GET.get("specialization") or "").strip(),
        "level": (request.GET.get("level") or "").strip(),
        "supervisor": (request.GET.get("supervisor") or "").strip(),
        "keyword": (request.GET.get("keyword") or "").strip(),
    }
    context = title_bank_services.build_previous_completed_projects_page_context(
        request.user,
        filters=filters,
        all_history=request.GET.get("all_history") == "1",
    )
    context["level_choices"] = ProjectCoordinatorLevel.choices
    return render(request, "final_year_projects/previous_completed_projects.html", context)


@login_required
@require_http_methods(["GET", "POST"])
def fyp_cycle_create(request):
    _guard_entry(request.user)
    if not perm.user_may_create_unit_cycle(request.user):
        return HttpResponseForbidden("Only Unit Project Coordinators may create FYP cycles.")
    if request.user.is_superuser and request.GET.get("manual") == "1":
        if request.method == "POST":
            form = FYPUnitCycleForm(request.POST, user=request.user)
            if form.is_valid():
                try:
                    cycle = cycle_services.create_unit_cycle(
                        user=request.user,
                        unit=form.cleaned_data["unit"],
                        branch=form.cleaned_data["branch"],
                        academic_year=form.cleaned_data["academic_year"],
                        semester=form.cleaned_data["semester"],
                        proposal_deadline=form.cleaned_data["proposal_deadline"],
                        hou_review_deadline=form.cleaned_data.get("hou_review_deadline"),
                        specializations=form.cleaned_data.get("specializations"),
                    )
                except ValueError as e:
                    messages.error(request, str(e))
                else:
                    messages.success(request, f"FYP cycle “{cycle.display_name}” created.")
                    return redirect("final_year_projects:cycle_detail", pk=cycle.pk)
        else:
            form = FYPUnitCycleForm(user=request.user)
        return render(
            request,
            "final_year_projects/cycle_create.html",
            {"form": form, "manual_create": True},
        )
    if request.method == "POST":
        choice = (request.POST.get("choice") or "").strip()
        if choice not in ("current", "next"):
            messages.error(request, "Select a valid semester option.")
            return redirect("final_year_projects:cycle_create")
        from .term_resolution import resolve_fyp_cycle_term_options

        options = resolve_fyp_cycle_term_options()
        option = options[choice]
        try:
            cycle, created = cycle_services.create_or_get_unit_cycle_for_term_option(
                user=request.user,
                option=option,
            )
        except ValueError as e:
            messages.error(request, str(e))
            return redirect("final_year_projects:cycle_create")
        if created:
            messages.success(request, f"FYP cycle “{cycle.display_name}” created.")
        else:
            messages.info(request, f"The cycle “{cycle.display_name}” already exists.")
        return redirect("final_year_projects:cycle_detail", pk=cycle.pk)
    try:
        option_cards = cycle_services.build_cycle_create_option_cards(user=request.user)
    except ValueError as e:
        messages.error(request, str(e))
        return redirect("final_year_projects:home")
    return render(
        request,
        "final_year_projects/cycle_create_choose.html",
        {
            "option_cards": option_cards,
            "is_superuser": request.user.is_superuser,
        },
    )


@login_required
def fyp_cycle_detail(request, pk: int):
    _guard_entry(request.user)
    cycle = get_object_or_404(
        FYPUnitCycle.objects.prefetch_related("specialization_records"),
        pk=pk,
    )
    if not perm.user_may_view_unit_cycle(request.user, cycle):
        return HttpResponseForbidden("You cannot view this cycle.")
    specialization_cards = []
    visible_templates = []
    for child in cycle.specialization_records.order_by("specialization"):
        if perm.user_may_view_template(request.user, child):
            visible_templates.append(child)
            card = fyp_metrics.build_cycle_specialization_card(child)
            card["dashboard_url"] = reverse(
                "final_year_projects:specialization_dashboard",
                args=[cycle.pk, child.pk],
            )
            specialization_cards.append(card)
    rollup = fyp_metrics.build_cycle_rollup_metrics(cycle, visible_templates)
    from .cycle_display import (
        cycle_term_label,
        staff_cycle_status_badge,
        staff_cycle_status_label,
    )

    can_delete = cycle_services.cycle_is_deletable(request.user, cycle)
    can_archive = (
        request.user.is_superuser
        and perm.user_may_archive_unit_cycle(request.user, cycle)
        and cycle.status != FYPUnitCycle.STATUS_ARCHIVED
        and not can_delete
    )
    can_purge = cycle_services.cycle_is_purgeable(request.user, cycle)
    can_edit_deadlines = perm.user_may_edit_unit_cycle_deadlines(request.user, cycle)
    cycle_action_cards = cycle_dashboard.build_cycle_action_cards(
        request.user,
        cycle=cycle,
        visible_templates=visible_templates,
        rollup=rollup,
    )
    return render(
        request,
        "final_year_projects/cycle_detail.html",
        {
            "cycle": cycle,
            "cycle_term_label": cycle_term_label(
                semester=cycle.semester, academic_year=cycle.academic_year
            ),
            "cycle_status_label": staff_cycle_status_label(cycle),
            "cycle_status_badge": staff_cycle_status_badge(cycle),
            "show_cycle_status": cycle.status == FYPUnitCycle.STATUS_ARCHIVED,
            "specialization_cards": specialization_cards,
            "cycle_action_cards": cycle_action_cards,
            "rollup": rollup,
            "specialization_count": cycle.specialization_records.count(),
            "can_admin_setup": request.user.is_superuser,
            "can_delete": can_delete,
            "can_archive": can_archive,
            "can_purge": can_purge,
            "can_edit_deadlines": can_edit_deadlines,
            "read_only": not perm.user_may_create_unit_cycle(request.user)
            and not request.user.is_superuser,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_cycle_proposal_deadline(request, pk: int):
    _guard_entry(request.user)
    cycle = get_object_or_404(FYPUnitCycle, pk=pk)
    if not perm.user_may_view_unit_cycle(request.user, cycle):
        return HttpResponseForbidden("You cannot view this cycle.")
    if not perm.user_may_edit_unit_cycle_deadlines(request.user, cycle):
        return HttpResponseForbidden("You cannot update deadlines for this cycle.")
    if request.method == "POST":
        form = FYPUnitCycleProposalDeadlineForm(request.POST)
        if form.is_valid():
            try:
                cycle_services.update_cycle_proposal_deadline(
                    cycle=cycle,
                    user=request.user,
                    deadline=form.cleaned_data["deadline"],
                )
            except ValueError as e:
                messages.error(request, str(e))
            else:
                messages.success(request, "Proposal deadline updated.")
                return redirect("final_year_projects:cycle_detail", pk=pk)
    else:
        initial = {}
        if cycle.proposal_deadline:
            initial["deadline"] = cycle.proposal_deadline
        form = FYPUnitCycleProposalDeadlineForm(initial=initial)
    action_label = "Update proposal deadline" if cycle.proposal_deadline else "Set proposal deadline"
    return render(
        request,
        "final_year_projects/cycle_deadline_edit.html",
        {
            "cycle": cycle,
            "form": form,
            "page_title": action_label,
            "submit_label": "Save proposal deadline",
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_cycle_hou_deadline(request, pk: int):
    _guard_entry(request.user)
    cycle = get_object_or_404(FYPUnitCycle, pk=pk)
    if not perm.user_may_view_unit_cycle(request.user, cycle):
        return HttpResponseForbidden("You cannot view this cycle.")
    if not perm.user_may_edit_unit_cycle_deadlines(request.user, cycle):
        return HttpResponseForbidden("You cannot update deadlines for this cycle.")
    if request.method == "POST":
        form = FYPUnitCycleHouDeadlineForm(request.POST)
        if form.is_valid():
            try:
                cycle_services.update_cycle_hou_review_deadline(
                    cycle=cycle,
                    user=request.user,
                    deadline=form.cleaned_data.get("deadline"),
                )
            except ValueError as e:
                messages.error(request, str(e))
            else:
                messages.success(request, "Head of Unit review deadline updated.")
                return redirect("final_year_projects:cycle_detail", pk=pk)
    else:
        initial = {}
        if cycle.hou_review_deadline:
            initial["deadline"] = cycle.hou_review_deadline
        form = FYPUnitCycleHouDeadlineForm(initial=initial)
    action_label = (
        "Update HoU review deadline" if cycle.hou_review_deadline else "Set HoU review deadline"
    )
    return render(
        request,
        "final_year_projects/cycle_deadline_edit.html",
        {
            "cycle": cycle,
            "form": form,
            "page_title": action_label,
            "submit_label": "Save HoU review deadline",
        },
    )


@login_required
def fyp_specialization_dashboard(request, cycle_pk: int, template_pk: int):
    _guard_entry(request.user)
    cycle, template, denied = _get_scoped_cycle_template(request, cycle_pk, template_pk)
    if denied:
        return denied
    metric_data = fyp_metrics.build_specialization_metrics(template)
    primary_cards = spec_dashboard.build_specialization_primary_cards(
        request.user,
        cycle=cycle,
        template=template,
        metrics=metric_data,
    )
    can_manage_coordinators = spec_dashboard.user_may_manage_level_project_coordinators(
        request.user, template
    )
    from . import hou_package_display as hou_display

    hou_package = hou_display.build_hou_package_context(request.user, template)
    hou_package_card = hou_display.build_hou_package_dashboard_card(
        request.user,
        cycle=cycle,
        template=template,
        package_ctx=hou_package,
    )
    return render(
        request,
        "final_year_projects/specialization_dashboard.html",
        {
            "cycle": cycle,
            "template": template,
            "dashboard_title": spec_dashboard.specialization_dashboard_title(template),
            "metrics": metric_data,
            "primary_cards": primary_cards,
            "hou_package_card": hou_package_card,
            "can_manage_coordinators": can_manage_coordinators,
            "coordinator_manage_url": reverse(
                "final_year_projects:specialization_level_coordinators",
                args=[cycle.pk, template.pk],
            ),
            "can_access_setup": spec_dashboard.user_may_access_cycle_setup(request.user, template),
            "read_only": not perm.user_may_edit_template_metadata(request.user, template)
            and not request.user.is_superuser,
        },
    )


@login_required
def fyp_specialization_proposals(request, cycle_pk: int, template_pk: int):
    _guard_entry(request.user)
    cycle, template, denied = _get_scoped_cycle_template(request, cycle_pk, template_pk)
    if denied:
        return denied
    template = get_object_or_404(
        FYPTemplate.objects.prefetch_related(
            "project_coordinators__user__staff_profile",
            "panel_memberships",
            Prefetch(
                "supervisor_assignments",
                queryset=FYPSupervisorAssignment.objects.select_related(
                    "supervisor", "supervisor__staff_profile"
                ).prefetch_related("proposals", "proposals__students", "proposals__panel_reviews", "proposals__ai_reviews", "proposals__coordinator_reviews"),
            ),
        ),
        pk=template.pk,
    )
    page_ctx = fyp_proposals_display.build_proposals_page_context(
        user=request.user,
        cycle=cycle,
        template=template,
    )
    return render(
        request,
        "final_year_projects/specialization_proposals.html",
        {
            "cycle": cycle,
            "template": template,
            "dashboard_title": spec_dashboard.specialization_dashboard_title(template),
            "dashboard_url": reverse(
                "final_year_projects:specialization_dashboard",
                args=[cycle.pk, template.pk],
            ),
            "home_url": reverse("final_year_projects:home"),
            **page_ctx,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_specialization_proposal_detail(request, cycle_pk: int, template_pk: int, proposal_pk: int):
    _guard_entry(request.user)
    cycle, template, denied = _get_scoped_cycle_template(request, cycle_pk, template_pk)
    if denied:
        return denied
    template = FYPTemplate.objects.prefetch_related("panel_memberships").get(pk=template.pk)
    proposal = get_object_or_404(
        FYPProposal.objects.select_related("assignment__supervisor", "assignment__template").prefetch_related(
            "students",
            "panel_reviews__panelist",
            "ai_reviews",
            "coordinator_reviews__decided_by",
            "coordinator_reviews__decided_by__staff_profile",
            "coordinator_reviews__ai_review",
        ).select_related("project_workspace"),
        pk=proposal_pk,
        assignment__template=template,
    )
    if not perm.user_may_view_proposal(request.user, proposal):
        return HttpResponseForbidden("You cannot view this proposal.")
    read_only = perm.user_is_hou_for_template(request.user, template) or perm.user_is_hod_for_template(
        request.user, template
    )
    if request.user.is_superuser:
        read_only = False

    from_hou_review = request.GET.get("from_hou") == "1"
    if request.method == "POST" and (request.POST.get("action") or "").strip() == "return_proposal":
        template = FYPTemplate.objects.get(pk=template.pk)
        if not perm.user_may_review_hou_package_phase4(request.user, template):
            return HttpResponseForbidden("You cannot return this proposal.")
        remarks = (request.POST.get("remarks") or "").strip()
        if not remarks:
            messages.error(request, "Remarks are required when returning a proposal.")
        else:
            from . import hou_package_services as hou_pkg

            try:
                hou_pkg.hou_return_proposal_phase4(
                    template=template,
                    proposal=proposal,
                    actor=request.user,
                    remarks=remarks,
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Proposal returned for correction.")
                next_url = (request.POST.get("next") or "").strip()
                if next_url:
                    return redirect(next_url)
                if from_hou_review:
                    return redirect("final_year_projects:hou_review", pk=template.pk)
                return _redirect_proposal_detail(proposal=proposal, cycle=cycle)

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "route_hou_return_to_lpc":
            from . import hou_return_routing_services as hou_route

            routing_note = (request.POST.get("routing_note") or "").strip()
            try:
                hou_route.route_hou_return_to_lpc_phase4(
                    proposal=proposal,
                    actor=request.user,
                    routing_note=routing_note,
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(
                    request,
                    "Returned proposal routed to the Level Project Coordinator.",
                )
                proposal.refresh_from_db()
                return _redirect_proposal_detail(proposal=proposal, cycle=cycle)
        elif action == "route_hou_return_supervisor_replacement":
            from . import hou_return_routing_services as hou_route

            routing_note = (request.POST.get("routing_note") or "").strip()
            try:
                replacement = hou_route.route_hou_return_to_supervisor_replacement_phase4(
                    proposal=proposal,
                    actor=request.user,
                    routing_note=routing_note,
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Replacement proposal requested from supervisor.")
                return redirect(
                    "final_year_projects:specialization_proposal_detail",
                    cycle_pk=cycle.pk,
                    template_pk=template.pk,
                    proposal_pk=replacement.pk,
                )

    coordinator_form = CoordinatorProposalDecisionForm()
    coordinator_correction_form = CoordinatorDecisionCorrectionForm(proposal=proposal)
    if request.method == "POST" and request.POST.get("form_kind") == "coordinator_decision":
        if not getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False):
            return HttpResponseForbidden("Coordinator proposal review is not enabled.")
        coordinator_form = CoordinatorProposalDecisionForm(request.POST)
        if coordinator_form.is_valid():
            try:
                coordinator_review_services.record_coordinator_proposal_decision(
                    proposal=proposal,
                    decision=coordinator_form.cleaned_data["decision"],
                    decided_by=request.user,
                    remarks=coordinator_form.cleaned_data.get("remarks") or "",
                    approved_title=coordinator_form.cleaned_data.get("approved_title") or "",
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Coordinator decision recorded.")
                proposal.refresh_from_db()
                return _redirect_proposal_detail(proposal=proposal, cycle=cycle)
    elif request.method == "POST" and request.POST.get("form_kind") == "coordinator_decision_correction":
        if not getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False):
            return HttpResponseForbidden("Coordinator proposal review is not enabled.")
        coordinator_correction_form = CoordinatorDecisionCorrectionForm(
            request.POST, proposal=proposal
        )
        if coordinator_correction_form.is_valid():
            try:
                coordinator_review_services.correct_coordinator_proposal_decision(
                    proposal=proposal,
                    new_decision=coordinator_correction_form.cleaned_data["new_decision"],
                    corrected_by=request.user,
                    correction_reason=coordinator_correction_form.cleaned_data["correction_reason"],
                    remarks=coordinator_correction_form.cleaned_data.get("remarks") or "",
                    approved_title=coordinator_correction_form.cleaned_data.get("approved_title") or "",
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Coordinator decision corrected.")
                proposal.refresh_from_db()
                return _redirect_proposal_detail(proposal=proposal, cycle=cycle)

    from .student_workspace_display import build_student_workspace_entry_context

    student_workspace = build_student_workspace_entry_context(
        request.user, proposal=proposal, template=template
    )
    workspace = student_workspace.get("open_workspace")
    if review_display.prefer_ai_coordinator_on_cycle_pages():
        panel_fields = review_display.empty_panel_detail_context()
    else:
        panel_counts = fyp_proposals_display._panel_counts_for_template(template)
        panel_fields = review_display.build_proposal_card_panel_fields(
            request.user,
            proposal=proposal,
            template=template,
            read_only=read_only,
            panel_counts=panel_counts,
        )
    ai_ctx = review_display.build_ai_review_card_context(request.user, proposal=proposal)
    coord_card = review_display.build_coordinator_decision_card_context(request.user, proposal=proposal)
    coord_form_ctx = review_display.build_coordinator_decision_form_context(
        request.user, proposal=proposal
    )
    coord_correction_ctx = review_display.build_coordinator_decision_correction_context(
        request.user, proposal=proposal
    )
    detail_badge_label, detail_badge_key = review_display.proposal_detail_main_badge(proposal)
    from . import hou_package_display as hou_display

    hou_package = hou_display.build_hou_package_context(request.user, template)
    proposal_hou = hou_display.build_proposal_hou_detail_fields(
        request.user,
        template=template,
        proposal=proposal,
        package_ctx=hou_package,
    )
    hou_review_url = ""
    hou_return_modal = None
    can_hou_return_proposal = False
    if from_hou_review and perm.user_is_hou_for_template(request.user, template):
        hou_review_url = reverse("final_year_projects:hou_review", args=[template.pk])
    if perm.user_may_review_hou_package_phase4(request.user, template):
        from . import hou_review_display as hou_rev_display

        hou_card = hou_rev_display.build_hou_review_proposal_card(
            template,
            proposal,
            cycle=cycle,
            can_act=True,
        )
        can_hou_return_proposal = hou_card.get("can_hou_return", False)
        if can_hou_return_proposal:
            detail_post_url = (
                reverse(
                    "final_year_projects:specialization_proposal_detail",
                    args=[cycle.pk, template.pk, proposal.pk],
                )
                + "?from_hou=1"
            )
            hou_return_modal = hou_rev_display.build_hou_proposal_return_modal_fields(
                template,
                proposal,
                post_url=detail_post_url,
                next_url=hou_review_url or reverse("final_year_projects:hou_review", args=[template.pk]),
            )
    return render(
        request,
        "final_year_projects/specialization_proposal_detail.html",
        {
            "cycle": cycle,
            "template": template,
            "proposal": proposal,
            "page_title": f"{spec_dashboard.specialization_dashboard_title(template)} — Proposal",
            "dashboard_title": spec_dashboard.specialization_dashboard_title(template),
            "proposals_url": reverse(
                "final_year_projects:specialization_proposals",
                args=[cycle.pk, template.pk],
            ),
            "dashboard_url": reverse(
                "final_year_projects:specialization_dashboard",
                args=[cycle.pk, template.pk],
            ),
            "home_url": reverse("final_year_projects:home"),
            "status_display": review_display.proposal_status_display_for_ui(proposal),
            "status_badge": review_display.proposal_status_badge_key_for_ui(proposal),
            "detail_badge_label": detail_badge_label,
            "detail_badge_key": detail_badge_key,
            "ai_review_summary_line": review_display.ai_proposal_review_summary_line(
                ai_ctx.get("latest_review")
            ),
            "lpc_decision_summary_line": review_display.lpc_decision_summary_line(proposal),
            "proposal_content": review_display.build_proposal_content_context(proposal),
            "read_only": read_only,
            "workspace": workspace,
            "student_workspace": student_workspace,
            "hou_package_approved": perm.template_hou_package_approved(template),
            "hou_package": hou_package,
            "proposal_hou": proposal_hou,
            "hou_review_url": hou_review_url,
            "can_hou_return_proposal": can_hou_return_proposal,
            "hou_return_modal": hou_return_modal,
            "ai_review": ai_ctx,
            "coordinator_decision": coord_card,
            "coordinator_status_label": review_display.coordinator_decision_status_label(proposal),
            "coordinator_form_ctx": coord_form_ctx,
            "coordinator_form": coordinator_form,
            "coordinator_correction_ctx": coord_correction_ctx,
            "coordinator_correction_form": coordinator_correction_form,
            "request_ai_url": reverse(
                "final_year_projects:request_ai_proposal_review",
                args=[proposal.pk],
            ),
            "can_request_ai": (not read_only)
            and perm.user_may_request_ai_proposal_review(request.user, proposal),
            "can_revise": perm.user_may_revise_proposal_phase3(request.user, proposal),
            "revise_url": reverse("final_year_projects:proposal_revision", args=[proposal.pk]),
            "ai_coordinator_path": review_display.ai_coordinator_review_path_enabled(),
            **panel_fields,
        },
    )


@login_required
@require_POST
def fyp_request_ai_proposal_review(request, proposal_pk: int):
    _guard_entry(request.user)
    if not getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False):
        raise Http404("Not found")
    proposal, denied = _get_scoped_proposal(request, proposal_pk)
    if denied:
        return denied
    policy = ai_review_services.resolve_proposal_ai_review_request_policy(request.user, proposal)
    if not policy.allowed:
        messages.error(
            request,
            policy.message or "You cannot request AI-assisted review for this proposal.",
        )
        return _redirect_proposal_detail(proposal=proposal)
    try:
        review = ai_review_services.request_proposal_ai_review(
            proposal=proposal, requested_by=request.user
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        if review.status == FYPProposalAIReviewStatus.FAILED:
            messages.error(
                request,
                review.user_message
                or "AI-assisted review could not be completed. You may retry or proceed according to department policy.",
            )
        elif review.status == FYPProposalAIReviewStatus.COMPLETED:
            messages.success(
                request,
                "AI-assisted review guidance is ready for coordinator review.",
            )
        elif review.status in (
            FYPProposalAIReviewStatus.PENDING,
            FYPProposalAIReviewStatus.PROCESSING,
        ):
            try:
                from .ai_review_provider import configured_fyp_ai_provider

                if configured_fyp_ai_provider() == "platform_ai":
                    messages.success(
                        request,
                        "AI-assisted review has been queued. You can return to this proposal shortly.",
                    )
                else:
                    messages.info(request, "AI-assisted review is being prepared.")
            except Exception:
                messages.info(request, "AI-assisted review is being prepared.")
        else:
            messages.info(request, "AI-assisted review is being prepared.")
    return _redirect_proposal_detail(proposal=proposal)


@login_required
@require_http_methods(["GET"])
def fyp_proposal_ai_review_poll(request, proposal_pk: int):
    _guard_entry(request.user)
    if not getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False):
        raise Http404("Not found")
    proposal, denied = _get_scoped_proposal(request, proposal_pk)
    if denied:
        return denied
    if not perm.user_may_view_proposal(request.user, proposal):
        return HttpResponseForbidden("You cannot view this proposal.")
    latest = ai_review_services.get_latest_ai_review(proposal)
    status = latest.status if latest else ""
    should_poll = review_display.ai_review_should_auto_refresh(proposal)
    return JsonResponse(
        {
            "status": status,
            "should_poll": should_poll,
        }
    )


@login_required
@require_POST
def fyp_specialization_proposal_delete_empty(request, cycle_pk: int, template_pk: int, proposal_pk: int):
    _guard_entry(request.user)
    cycle, template, denied = _get_scoped_cycle_template(request, cycle_pk, template_pk)
    if denied:
        return denied
    proposal = get_object_or_404(
        FYPProposal.objects.select_related("assignment__template"),
        pk=proposal_pk,
        assignment__template=template,
    )
    if not perm.user_may_delete_empty_proposal_request(request.user, proposal):
        return HttpResponseForbidden("You cannot remove this proposal request.")
    try:
        services.delete_empty_proposal_request(proposal=proposal, actor=request.user)
    except ValueError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, "Empty proposal request removed.")
    return redirect(
        "final_year_projects:specialization_proposals",
        cycle_pk=cycle.pk,
        template_pk=template.pk,
    )


@login_required
def fyp_specialization_workspaces(request, cycle_pk: int, template_pk: int):
    _guard_entry(request.user)
    cycle, template, denied = _get_scoped_cycle_template(request, cycle_pk, template_pk)
    if denied:
        return denied
    template = get_object_or_404(
        FYPTemplate.objects.prefetch_related(
            "project_coordinators__user__staff_profile",
            Prefetch(
                "supervisor_assignments",
                queryset=FYPSupervisorAssignment.objects.select_related(
                    "supervisor", "supervisor__staff_profile"
                ).prefetch_related("proposals", "proposals__students"),
            ),
        ),
        pk=template.pk,
    )
    from . import workspaces_display as fyp_workspaces_display

    page_ctx = fyp_workspaces_display.build_workspaces_page_context(
        user=request.user,
        cycle=cycle,
        template=template,
    )
    return render(
        request,
        "final_year_projects/specialization_workspaces.html",
        {
            "cycle": cycle,
            "template": template,
            "dashboard_title": spec_dashboard.specialization_dashboard_title(template),
            "dashboard_url": reverse(
                "final_year_projects:specialization_dashboard",
                args=[cycle.pk, template.pk],
            ),
            "home_url": reverse("final_year_projects:home"),
            **page_ctx,
        },
    )


@login_required
def fyp_project_workspace_detail(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    from . import workspace_detail_display as ws_detail

    ctx = ws_detail.build_project_workspace_detail_context(
        user=request.user,
        workspace=workspace,
    )
    template = workspace.template
    cycle = workspace.unit_cycle
    return render(
        request,
        "final_year_projects/project_workspace_detail.html",
        {
            **ctx,
            "page_title": "FYP Project Workspace",
            "home_url": reverse("final_year_projects:home"),
            "dashboard_url": reverse(
                "final_year_projects:specialization_dashboard",
                args=[cycle.pk, template.pk],
            ),
            "workspaces_url": reverse(
                "final_year_projects:specialization_workspaces",
                args=[cycle.pk, template.pk],
            ),
            "read_only": not perm.user_may_manage_project_workspace(request.user, workspace),
        },
    )


def _logbook_page_context(*, workspace: FYPProjectWorkspace, page_title: str) -> dict:
    template = workspace.template
    cycle = workspace.unit_cycle
    return {
        "page_title": page_title,
        "workspace": workspace,
        "template": template,
        "cycle": cycle,
        "home_url": reverse("final_year_projects:home"),
        "dashboard_url": reverse(
            "final_year_projects:specialization_dashboard",
            args=[cycle.pk, template.pk],
        ),
        "workspaces_url": reverse(
            "final_year_projects:specialization_workspaces",
            args=[cycle.pk, template.pk],
        ),
        "workspace_url": reverse(
            "final_year_projects:project_workspace_detail",
            args=[workspace.pk],
        ),
    }


def _parse_logbook_attendance_post(request, attendance_rows) -> dict:
    data = {}
    for row in attendance_rows:
        student_pk = getattr(row, "proposal_student_id", None)
        if not student_pk:
            continue
        data[str(student_pk)] = {
            "status": (request.POST.get(f"attendance_status_{student_pk}") or "NOT_SET").strip(),
            "notes": (request.POST.get(f"attendance_notes_{student_pk}") or "").strip(),
        }
    return data


def _logbook_attendance_form_context(*, entry, workspace, user):
    from types import SimpleNamespace

    from . import logbook_services as lb_services
    from .models import FYPProjectLogbookEntryAttendanceStatus

    if entry is not None:
        rows = lb_services.get_logbook_entry_attendance_rows(entry)
        can_edit = perm.user_may_edit_logbook_entry_attendance(user, entry)
    else:
        rows = [
            SimpleNamespace(
                proposal_student=student,
                proposal_student_id=student.pk,
                attendance_status=FYPProjectLogbookEntryAttendanceStatus.NOT_SET,
                notes="",
            )
            for student in workspace.proposal.students.order_by("student_name", "pk")
        ]
        can_edit = perm.user_may_create_logbook_entry(user, workspace)
    return {
        "attendance_rows": rows,
        "can_edit_attendance": can_edit,
        "attendance_status_choices": FYPProjectLogbookEntryAttendanceStatus.choices,
    }


def _get_scoped_logbook_entry(request, entry_pk: int):
    entry = get_object_or_404(
        FYPProjectLogbookEntry.objects.select_related(
            "workspace",
            "workspace__template",
            "workspace__unit_cycle",
            "workspace__supervisor",
            "workspace__supervisor__staff_profile",
            "created_by",
            "reviewed_by",
        ),
        pk=entry_pk,
    )
    if not perm.user_may_view_logbook_entry(request.user, entry):
        return entry, HttpResponseForbidden("You cannot view this logbook entry.")
    return entry, None


@login_required
@require_http_methods(["GET", "POST"])
def fyp_logbook_entry_create(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    if not perm.user_may_create_logbook_entry(request.user, workspace):
        return HttpResponseForbidden("You cannot create logbook entries for this workspace.")
    from . import logbook_services as lb_services

    form = FYPProjectLogbookEntryForm()
    attendance_ctx = _logbook_attendance_form_context(
        entry=None, workspace=workspace, user=request.user
    )
    if request.method == "POST":
        form = FYPProjectLogbookEntryForm(request.POST)
        if form.is_valid():
            try:
                entry = lb_services.create_logbook_entry(
                    workspace=workspace,
                    user=request.user,
                    entry_date=form.cleaned_data["entry_date"],
                    week_no=form.cleaned_data["week_no"],
                    meeting_type=form.cleaned_data["meeting_type"],
                    work_completed=form.cleaned_data["work_completed"],
                    issues_or_challenges=form.cleaned_data["issues_or_challenges"],
                    next_actions=form.cleaned_data["next_actions"],
                    supervisor_feedback=form.cleaned_data["supervisor_feedback"],
                )
                if attendance_ctx["can_edit_attendance"]:
                    rows = lb_services.get_logbook_entry_attendance_rows(entry)
                    lb_services.update_logbook_entry_attendance(
                        entry,
                        _parse_logbook_attendance_post(request, rows),
                        user=request.user,
                    )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Logbook entry saved as draft.")
                return redirect("final_year_projects:logbook_entry_detail", entry_pk=entry.pk)
    return render(
        request,
        "final_year_projects/logbook_entry_form.html",
        {
            **_logbook_page_context(workspace=workspace, page_title="Add logbook entry"),
            **attendance_ctx,
            "form": form,
            "submit_label": "Save draft entry",
            "form_action": reverse(
                "final_year_projects:logbook_entry_create",
                args=[workspace.pk],
            ),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_logbook_entry_detail(request, entry_pk: int):
    _guard_entry(request.user)
    entry, denied = _get_scoped_logbook_entry(request, entry_pk)
    if denied:
        return denied
    from . import logbook_services as lb_services

    workspace = entry.workspace
    can_edit = perm.user_may_edit_logbook_entry(request.user, entry)
    can_finalize = perm.user_may_finalize_logbook_entry(request.user, entry)
    can_delete = perm.user_may_delete_logbook_entry(request.user, entry)
    from . import document_exports as doc_exports

    exports_enabled = doc_exports.require_fyp_docx_exports_enabled()
    can_export_logbook = (
        exports_enabled
        and entry.status == FYPProjectLogbookEntryStatus.REVIEWED
        and perm.user_may_export_project_group_logbook_entry_docx(request.user, entry)
    )
    can_export_logbook_working_copy = (
        exports_enabled
        and entry.status != FYPProjectLogbookEntryStatus.REVIEWED
        and perm.user_may_export_working_copy_fyp_docx(request.user, workspace)
    )
    attendance_rows = lb_services.get_logbook_entry_attendance_rows(entry)

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        try:
            if action == "finalize" and can_finalize:
                lb_services.finalize_logbook_entry(entry=entry, user=request.user)
                messages.success(request, "Logbook entry finalized.")
            elif action == "delete" and can_delete:
                lb_services.delete_logbook_entry(entry=entry, user=request.user)
                messages.success(request, "Draft logbook entry deleted.")
                return redirect(
                    "final_year_projects:project_workspace_detail",
                    workspace_pk=workspace.pk,
                )
            else:
                messages.error(request, "This action is not permitted.")
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect("final_year_projects:logbook_entry_detail", entry_pk=entry.pk)

    return render(
        request,
        "final_year_projects/logbook_entry_detail.html",
        {
            **_logbook_page_context(workspace=workspace, page_title=f"Logbook entry #{entry.entry_no}"),
            "entry": entry,
            "can_edit": can_edit,
            "can_finalize": can_finalize,
            "can_delete": can_delete,
            "edit_url": reverse("final_year_projects:logbook_entry_edit", args=[entry.pk]),
            "can_export_logbook": can_export_logbook,
            "can_export_logbook_working_copy": can_export_logbook_working_copy,
            "logbook_export_url": reverse(
                "final_year_projects:project_group_logbook_entry_docx_export",
                args=[entry.pk],
            ),
            "show_logbook_export_pending_note": (
                exports_enabled
                and perm.user_may_export_project_group_logbook_entry_docx(request.user, entry)
                and not can_export_logbook
                and not can_export_logbook_working_copy
                and entry.status != FYPProjectLogbookEntryStatus.REVIEWED
            ),
            "attendance_rows": attendance_rows,
            "can_edit_attendance": perm.user_may_edit_logbook_entry_attendance(
                request.user, entry
            ),
            "attendance_status_choices": FYPProjectLogbookEntryAttendanceStatus.choices,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_logbook_entry_edit(request, entry_pk: int):
    _guard_entry(request.user)
    entry, denied = _get_scoped_logbook_entry(request, entry_pk)
    if denied:
        return denied
    if not perm.user_may_edit_logbook_entry(request.user, entry):
        return HttpResponseForbidden("You cannot edit this logbook entry.")
    from . import logbook_services as lb_services

    workspace = entry.workspace
    if request.method == "POST":
        form = FYPProjectLogbookEntryForm(request.POST)
        attendance_ctx = _logbook_attendance_form_context(
            entry=entry, workspace=workspace, user=request.user
        )
        if form.is_valid():
            try:
                lb_services.update_logbook_entry(
                    entry=entry,
                    user=request.user,
                    entry_date=form.cleaned_data["entry_date"],
                    week_no=form.cleaned_data["week_no"],
                    meeting_type=form.cleaned_data["meeting_type"],
                    work_completed=form.cleaned_data["work_completed"],
                    issues_or_challenges=form.cleaned_data["issues_or_challenges"],
                    next_actions=form.cleaned_data["next_actions"],
                    supervisor_feedback=form.cleaned_data["supervisor_feedback"],
                )
                if attendance_ctx["can_edit_attendance"]:
                    rows = lb_services.get_logbook_entry_attendance_rows(entry)
                    lb_services.update_logbook_entry_attendance(
                        entry,
                        _parse_logbook_attendance_post(request, rows),
                        user=request.user,
                    )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Logbook entry updated.")
                return redirect("final_year_projects:logbook_entry_detail", entry_pk=entry.pk)
    else:
        form = FYPProjectLogbookEntryForm(
            initial={
                "entry_date": entry.entry_date,
                "week_no": entry.week_no,
                "meeting_type": entry.meeting_type,
                "work_completed": entry.work_completed,
                "issues_or_challenges": entry.issues_or_challenges,
                "next_actions": entry.next_actions,
                "supervisor_feedback": entry.supervisor_feedback,
            }
        )
        attendance_ctx = _logbook_attendance_form_context(
            entry=entry, workspace=workspace, user=request.user
        )
    return render(
        request,
        "final_year_projects/logbook_entry_form.html",
        {
            **_logbook_page_context(workspace=workspace, page_title=f"Edit logbook entry #{entry.entry_no}"),
            **attendance_ctx,
            "form": form,
            "entry": entry,
            "submit_label": "Save changes",
            "form_action": reverse("final_year_projects:logbook_entry_edit", args=[entry.pk]),
            "can_finalize": perm.user_may_finalize_logbook_entry(request.user, entry),
            "detail_url": reverse("final_year_projects:logbook_entry_detail", args=[entry.pk]),
        },
    )


def _workspace_page_context(*, workspace: FYPProjectWorkspace, page_title: str) -> dict:
    return _logbook_page_context(workspace=workspace, page_title=page_title)


@login_required
def fyp_supervisor_assessment_detail(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    if not perm.user_may_view_supervisor_assessment(request.user, workspace):
        return HttpResponseForbidden("You cannot view this supervisor assessment.")
    from . import supervisor_assessment_services as sa_services
    from . import document_exports as doc_exports

    assessment = getattr(workspace, "supervisor_assessment", None)
    summary = sa_services.get_workspace_supervisor_assessment_summary(workspace)
    mark_rows = []
    if assessment is not None:
        mark_rows = list(
            assessment.student_marks.select_related("proposal_student").order_by(
                "student_name_snapshot", "pk"
            )
        )
    can_edit = assessment is not None and perm.user_may_edit_supervisor_assessment(
        request.user, assessment
    )
    exports_enabled = doc_exports.require_fyp_docx_exports_enabled()
    can_export_mark_list = (
        exports_enabled
        and perm.user_may_export_supervisor_mark_list_docx(request.user, workspace)
        and summary.get("status_code") == FYPProjectSupervisorAssessmentStatus.FINALIZED
    )
    return render(
        request,
        "final_year_projects/supervisor_assessment_detail.html",
        {
            **_workspace_page_context(workspace=workspace, page_title="Supervisor assessment"),
            "assessment": assessment,
            "summary": summary,
            "mark_rows": mark_rows,
            "can_edit": can_edit,
            "can_enter": perm.user_may_enter_supervisor_assessment(request.user, workspace),
            "edit_url": reverse(
                "final_year_projects:supervisor_assessment_edit",
                args=[workspace.pk],
            ),
            "can_export_supervisor_mark_list": can_export_mark_list,
            "supervisor_mark_list_export_url": reverse(
                "final_year_projects:supervisor_mark_list_docx_export",
                args=[workspace.pk],
            ),
            "show_supervisor_mark_list_pending_note": (
                exports_enabled
                and perm.user_may_export_supervisor_mark_list_docx(request.user, workspace)
                and summary.get("status_code") != FYPProjectSupervisorAssessmentStatus.FINALIZED
            ),
            "supervisor_assessment_excluded_note": (
                sa_services.SUPERVISOR_ASSESSMENT_EXCLUDED_NOTE
                if summary["excluded_from_plan"]
                else ""
            ),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_supervisor_assessment_edit(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    from . import supervisor_assessment_services as sa_services

    if not perm.user_may_enter_supervisor_assessment(request.user, workspace):
        if perm.user_may_view_supervisor_assessment(request.user, workspace):
            return redirect(
                "final_year_projects:supervisor_assessment_detail",
                workspace_pk=workspace.pk,
            )
        return HttpResponseForbidden("You cannot edit this supervisor assessment.")
    try:
        assessment, _created = sa_services.get_or_create_supervisor_assessment(
            workspace, user=request.user
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)
    if not perm.user_may_edit_supervisor_assessment(request.user, assessment):
        return redirect(
            "final_year_projects:supervisor_assessment_detail",
            workspace_pk=workspace.pk,
        )
    summary = sa_services.get_workspace_supervisor_assessment_summary(workspace)
    mark_rows = list(
        assessment.student_marks.select_related("proposal_student").order_by(
            "student_name_snapshot", "pk"
        )
    )
    if request.method == "POST":
        try:
            sa_services.update_supervisor_assessment_marks(
                assessment, request.POST, user=request.user
            )
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Supervisor assessment draft saved.")
            return redirect(
                "final_year_projects:supervisor_assessment_edit",
                workspace_pk=workspace.pk,
            )
    return render(
        request,
        "final_year_projects/supervisor_assessment_edit.html",
        {
            **_workspace_page_context(workspace=workspace, page_title="Edit supervisor assessment"),
            "assessment": assessment,
            "summary": summary,
            "mark_rows": mark_rows,
            "detail_url": reverse(
                "final_year_projects:supervisor_assessment_detail",
                args=[workspace.pk],
            ),
            "finalize_url": reverse(
                "final_year_projects:supervisor_assessment_finalize",
                args=[workspace.pk],
            ),
            "supervisor_name": workspace.supervisor_name
            or (workspace.supervisor.get_full_name() if workspace.supervisor else "—"),
        },
    )


@login_required
@require_POST
def fyp_supervisor_assessment_finalize(request, workspace_pk: int):
    _guard_entry(request.user)
    workspace, denied = _get_scoped_workspace(request, workspace_pk)
    if denied:
        return denied
    from . import supervisor_assessment_services as sa_services

    assessment = getattr(workspace, "supervisor_assessment", None)
    if assessment is None:
        messages.error(request, "Supervisor assessment has not been started.")
        return redirect("final_year_projects:project_workspace_detail", workspace_pk=workspace.pk)
    try:
        sa_services.finalize_supervisor_assessment(assessment=assessment, user=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(
            "final_year_projects:supervisor_assessment_edit",
            workspace_pk=workspace.pk,
        )
    messages.success(request, "Supervisor assessment finalized.")
    return redirect(
        "final_year_projects:supervisor_assessment_detail",
        workspace_pk=workspace.pk,
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_assessment_task_plan(request, cycle_pk: int, template_pk: int):
    _guard_entry(request.user)
    cycle, template, denied = _get_scoped_cycle_template(request, cycle_pk, template_pk)
    if denied:
        return denied
    if not perm.user_may_view_assessment_plan(request.user, template):
        return HttpResponseForbidden("You cannot view this assessment task plan.")
    from . import assessment_plan_services as plan_services

    plan = plan_services.get_assessment_plan_for_template(template)
    plan_services.refresh_assessment_plan_for_display(plan)
    can_edit_perm = perm.user_may_edit_assessment_plan(request.user, template)
    can_edit = perm.user_may_edit_assessment_plan_content(request.user, template, plan)
    can_confirm_perm = perm.user_may_confirm_assessment_plan(request.user, template)
    item_form = FYPAssessmentPlanItemForm()
    edit_form = FYPAssessmentPlanItemEditForm()
    edit_item = None

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        try:
            if action == "create_plan" and can_edit:
                plan = plan_services.ensure_assessment_plan_draft(template=template, user=request.user)
                messages.success(request, "Assessment task plan draft created.")
            elif action == "add_item" and can_edit:
                if plan is None:
                    plan = plan_services.ensure_assessment_plan_draft(template=template, user=request.user)
                form = FYPAssessmentPlanItemForm(request.POST)
                if form.is_valid():
                    plan_services.add_assessment_plan_item(
                        plan=plan,
                        user=request.user,
                        task_type=form.cleaned_data["task_type"],
                        title=form.cleaned_data["title"],
                        description=form.cleaned_data["description"],
                        weight=form.cleaned_data["weight"],
                        due_date=form.cleaned_data["due_date"],
                    )
                    messages.success(request, "Assessment task added.")
                else:
                    item_form = form
                    messages.error(request, "Could not add assessment task.")
            elif action == "update_item" and can_edit and plan is not None:
                item = get_object_or_404(
                    FYPAssessmentTaskPlanItem, pk=request.POST.get("item_pk"), plan=plan
                )
                form = FYPAssessmentPlanItemEditForm(request.POST)
                if form.is_valid():
                    plan_services.update_assessment_plan_item(
                        item=item,
                        user=request.user,
                        title=form.cleaned_data["title"],
                        description=form.cleaned_data["description"],
                        weight=form.cleaned_data["weight"],
                        due_date=form.cleaned_data["due_date"],
                    )
                    messages.success(request, "Assessment task updated.")
                else:
                    edit_item = item
                    edit_form = form
                    messages.error(request, "Could not update assessment task.")
            elif action == "remove_item" and can_edit and plan is not None:
                item = get_object_or_404(FYPAssessmentTaskPlanItem, pk=request.POST.get("item_pk"), plan=plan)
                plan_services.remove_assessment_plan_item(item=item, user=request.user)
                messages.success(request, "Assessment task removed.")
            elif action == "confirm" and can_confirm_perm and plan is not None:
                plan_services.confirm_assessment_plan(plan=plan, user=request.user)
                messages.success(request, "Assessment plan confirmed and applied.")
            else:
                messages.error(request, "This action is not permitted.")
        except ValueError as exc:
            messages.error(request, str(exc))
        if action == "update_item" and edit_item is not None:
            readiness = plan_services.build_plan_readiness(plan)
            return render(
                request,
                "final_year_projects/assessment_task_plan.html",
                _assessment_plan_page_context(
                    request,
                    cycle=cycle,
                    template=template,
                    plan=plan,
                    item_form=item_form,
                    edit_form=edit_form,
                    edit_item=edit_item,
                    can_edit=can_edit,
                    can_create=can_edit_perm and plan is None,
                    can_confirm_perm=can_confirm_perm,
                    readiness=readiness,
                ),
            )
        return redirect(
            "final_year_projects:assessment_task_plan",
            cycle_pk=cycle.pk,
            template_pk=template.pk,
        )

    edit_pk = (request.GET.get("edit") or "").strip()
    if edit_pk and plan is not None and can_edit:
        edit_item = get_object_or_404(FYPAssessmentTaskPlanItem, pk=edit_pk, plan=plan)
        edit_form = FYPAssessmentPlanItemEditForm(
            initial={
                "title": edit_item.title,
                "description": edit_item.description,
                "weight": edit_item.weight,
                "due_date": edit_item.due_date,
            }
        )

    readiness = plan_services.build_plan_readiness(plan)
    return render(
        request,
        "final_year_projects/assessment_task_plan.html",
        _assessment_plan_page_context(
            request,
            cycle=cycle,
            template=template,
            plan=plan,
            item_form=item_form,
            edit_form=edit_form,
            edit_item=edit_item,
            can_edit=can_edit,
            can_create=can_edit_perm and plan is None,
            can_confirm_perm=can_confirm_perm,
            readiness=readiness,
        ),
    )


def _assessment_plan_page_context(
    request,
    *,
    cycle,
    template,
    plan,
    item_form,
    edit_form,
    edit_item,
    can_edit,
    can_create,
    can_confirm_perm,
    readiness,
):
    from . import assessment_plan_services as plan_services

    plan_confirmable = plan_services.assessment_plan_is_confirmable(plan)
    return {
        "cycle": cycle,
        "template": template,
        "dashboard_title": spec_dashboard.specialization_dashboard_title(template),
        "dashboard_url": reverse(
            "final_year_projects:specialization_dashboard",
            args=[cycle.pk, template.pk],
        ),
        "home_url": reverse("final_year_projects:home"),
        "plan": plan,
        "plan_status": plan_services.assessment_plan_status_label(plan),
        "status_guidance": plan_services.assessment_plan_status_guidance(plan),
        "readiness": readiness,
        "items": list(plan.items.all()) if plan else [],
        "item_form": item_form,
        "edit_form": edit_form,
        "edit_item": edit_item,
        "can_edit": can_edit,
        "can_create": can_create,
        "can_confirm": can_confirm_perm and plan_confirmable and readiness["is_ready"],
        "can_confirm_blocked": can_confirm_perm and plan_confirmable and not readiness["is_ready"],
        "read_only": not can_edit and not can_confirm_perm,
    }


@login_required
@require_http_methods(["GET", "POST"])
def fyp_cycle_delete(request, pk: int):
    _guard_entry(request.user)
    cycle = get_object_or_404(
        FYPUnitCycle.objects.prefetch_related("specialization_records"),
        pk=pk,
    )
    if not perm.user_may_delete_unit_cycle(request.user, cycle):
        return HttpResponseForbidden("You cannot delete this cycle.")
    specialization_count = cycle.specialization_records.count()
    if request.method == "POST":
        try:
            cycle_services.delete_empty_unit_cycle(cycle=cycle, user=request.user)
        except ValueError as e:
            messages.error(request, str(e))
            return redirect("final_year_projects:cycle_detail", pk=pk)
        messages.success(request, "Cycle deleted.")
        return redirect("final_year_projects:home")
    if not cycle_services.cycle_is_deletable(request.user, cycle):
        messages.error(request, cycle_services.cycle_delete_blocked_message(cycle))
        return redirect("final_year_projects:cycle_detail", pk=pk)
    return render(
        request,
        "final_year_projects/cycle_delete.html",
        {
            "cycle": cycle,
            "specialization_count": specialization_count,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_cycle_purge(request, pk: int):
    _guard_entry(request.user)
    cycle = get_object_or_404(FYPUnitCycle, pk=pk)
    if not perm.user_may_purge_unit_cycle(request.user, cycle):
        return HttpResponseForbidden("You cannot purge this cycle.")
    purge_summary = cycle_services.build_cycle_purge_summary(cycle)
    if request.method == "POST":
        form = FYPUnitCyclePurgeForm(request.POST)
        if form.is_valid():
            try:
                cycle_services.purge_unit_cycle(cycle=cycle, user=request.user)
            except ValueError as e:
                messages.error(request, str(e))
                return redirect("final_year_projects:cycle_detail", pk=pk)
            messages.success(request, "Test cycle purged permanently.")
            return redirect("final_year_projects:home")
    else:
        form = FYPUnitCyclePurgeForm()
    return render(
        request,
        "final_year_projects/cycle_purge.html",
        {
            "cycle": cycle,
            "form": form,
            "purge_summary": purge_summary,
            "confirmation_phrase": FYP_CYCLE_PURGE_CONFIRMATION_PHRASE,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_cycle_archive(request, pk: int):
    _guard_entry(request.user)
    cycle = get_object_or_404(FYPUnitCycle, pk=pk)
    if request.method == "POST":
        form = FYPUnitCycleArchiveForm(request.POST)
        if form.is_valid():
            try:
                cycle_services.archive_unit_cycle(
                    cycle=cycle,
                    user=request.user,
                    remarks=form.cleaned_data.get("remarks") or "",
                )
            except ValueError as e:
                messages.error(request, str(e))
            else:
                messages.success(request, "Cycle archived.")
                return redirect("final_year_projects:home")
    else:
        form = FYPUnitCycleArchiveForm()
    return render(
        request,
        "final_year_projects/cycle_archive.html",
        {"cycle": cycle, "form": form},
    )


@login_required
def fyp_list(request):
    _guard_entry(request.user)
    templates = _visible_templates(request.user)
    return render(
        request,
        "final_year_projects/list.html",
        {"templates": templates, "can_create": perm.user_may_create_template(request.user)},
    )


@login_required
def fyp_my_projects(request):
    _guard_entry(request.user)
    template_ids = visible_templates_qs(request.user).values_list("pk", flat=True)
    assignments = (
        FYPSupervisorAssignment.objects.filter(supervisor=request.user, template_id__in=template_ids)
        .select_related("template", "supervisor")
        .order_by("-template__created_at", "level", "pk")
    )
    return render(
        request,
        "final_year_projects/my_projects.html",
        {"assignments": assignments},
    )


@login_required
def fyp_proposals(request):
    _guard_entry(request.user)
    templates = _visible_templates(request.user)
    return render(
        request,
        "final_year_projects/proposals.html",
        {"templates": templates},
    )


@login_required
def fyp_exports(request):
    _guard_entry(request.user)
    rows = [
        {"template": template, "can_export": perm.user_may_export_docx(request.user, template)}
        for template in _visible_templates(request.user)
        if perm.user_may_export_docx(request.user, template)
    ]
    return render(
        request,
        "final_year_projects/exports.html",
        {"rows": rows, "cycle": None, "home_url": reverse("final_year_projects:home")},
    )


def _cycle_visible_templates(user, cycle: FYPUnitCycle) -> list[FYPTemplate]:
    return [
        child
        for child in cycle.specialization_records.order_by("specialization")
        if perm.user_may_view_template(user, child)
    ]


@login_required
def fyp_cycle_exports(request, pk: int):
    _guard_entry(request.user)
    cycle = get_object_or_404(FYPUnitCycle, pk=pk)
    if not perm.user_may_view_unit_cycle(request.user, cycle):
        return HttpResponseForbidden("You cannot view this cycle.")
    templates = _cycle_visible_templates(request.user, cycle)
    rows = [
        {"template": template, "can_export": perm.user_may_export_docx(request.user, template)}
        for template in templates
        if perm.user_may_export_docx(request.user, template)
    ]
    action_cards = cycle_dashboard.build_cycle_action_cards(
        request.user, cycle=cycle, visible_templates=templates
    )
    if not any(c["key"] == "exports" for c in action_cards):
        return HttpResponseForbidden("You cannot view exports for this cycle.")
    return render(
        request,
        "final_year_projects/exports.html",
        {
            "rows": rows,
            "cycle": cycle,
            "home_url": reverse("final_year_projects:cycle_detail", args=[cycle.pk]),
        },
    )


@login_required
def fyp_monitoring(request):
    _guard_entry(request.user)
    templates = _visible_templates(request.user)
    return render(
        request,
        "final_year_projects/monitoring.html",
        {"templates": templates, "cycle": None, "home_url": reverse("final_year_projects:home")},
    )


@login_required
def fyp_cycle_monitoring(request, pk: int):
    _guard_entry(request.user)
    cycle = get_object_or_404(FYPUnitCycle, pk=pk)
    if not perm.user_may_view_unit_cycle(request.user, cycle):
        return HttpResponseForbidden("You cannot view this cycle.")
    templates = _cycle_visible_templates(request.user, cycle)
    action_cards = cycle_dashboard.build_cycle_action_cards(
        request.user, cycle=cycle, visible_templates=templates
    )
    if not any(c["key"] == "monitoring" for c in action_cards):
        return HttpResponseForbidden("You cannot view monitoring for this cycle.")
    return render(
        request,
        "final_year_projects/monitoring.html",
        {
            "templates": templates,
            "cycle": cycle,
            "home_url": reverse("final_year_projects:cycle_detail", args=[cycle.pk]),
        },
    )


@login_required
def fyp_cycle_assessment_plans(request, pk: int):
    _guard_entry(request.user)
    cycle = get_object_or_404(
        FYPUnitCycle.objects.prefetch_related("specialization_records"),
        pk=pk,
    )
    if not perm.user_may_view_unit_cycle(request.user, cycle):
        return HttpResponseForbidden("You cannot view this cycle.")
    templates = _cycle_visible_templates(request.user, cycle)
    action_cards = cycle_dashboard.build_cycle_action_cards(
        request.user, cycle=cycle, visible_templates=templates
    )
    if not any(c["key"] == "assessment_plan" for c in action_cards):
        return HttpResponseForbidden("You cannot view assessment task plans for this cycle.")
    from .assessment_plan_services import assessment_plan_status_label, get_assessment_plan_for_template

    rows = []
    for template in templates:
        plan = get_assessment_plan_for_template(template)
        rows.append(
            {
                "template": template,
                "status_label": assessment_plan_status_label(plan),
                "url": reverse(
                    "final_year_projects:assessment_task_plan",
                    args=[cycle.pk, template.pk],
                ),
            }
        )
    return render(
        request,
        "final_year_projects/cycle_assessment_plans.html",
        {
            "cycle": cycle,
            "rows": rows,
            "home_url": reverse("final_year_projects:cycle_detail", args=[cycle.pk]),
        },
    )


@login_required
def fyp_level_proposals(request):
    _guard_entry(request.user)
    template_ids = visible_templates_qs(request.user).values_list("pk", flat=True)
    coordinator_rows = (
        FYPTemplateProjectCoordinator.objects.filter(user=request.user, template_id__in=template_ids)
        .select_related("template", "user")
        .order_by("-template__created_at", "level")
    )
    return render(
        request,
        "final_year_projects/level_proposals.html",
        {"coordinator_rows": coordinator_rows},
    )


@login_required
def fyp_level_workspaces(request):
    _guard_entry(request.user)
    return render(request, "final_year_projects/level_workspaces.html", {})


@login_required
def fyp_pending_tasks(request):
    _guard_entry(request.user)
    from .task_display import (
        coordinator_decision_task_context_line,
        coordinator_decision_task_object_label,
        coordinator_decision_task_requester_line,
        maybe_refresh_student_correction_task_record,
        maybe_refresh_supervisor_proposal_task_record,
        maybe_refresh_supervisor_revision_task_record,
        student_correction_task_context_line,
        student_correction_task_details_line,
        student_correction_task_display_title,
        student_correction_task_object_label,
        student_correction_task_requester_line,
        supervisor_proposal_task_context_line,
        supervisor_proposal_task_display_title,
        supervisor_proposal_task_object_label,
        supervisor_proposal_task_requester_line,
        supervisor_revision_task_context_line,
        supervisor_revision_task_display_title,
        supervisor_revision_task_object_label,
        supervisor_revision_task_requester_line,
    )
    from .tasks import (
        TASK_COORDINATOR_DECISION,
        TASK_STUDENT_CORRECTION_APPLY,
        TASK_STUDENT_CORRECTION_LPC_REVIEW,
        TASK_SUPERVISOR,
        TASK_SUPERVISOR_REVISION,
    )

    raw_tasks = list(
        _open_fyp_tasks_qs(request.user)
        .select_related("workflow", "workflow__created_by")
        .order_by("-created_at")[:50]
    )
    tasks = []
    for task in raw_tasks:
        row = {"task": task}
        if task.task_type == TASK_COORDINATOR_DECISION:
            row["object_label"] = coordinator_decision_task_object_label(task)
            row["context_line"] = coordinator_decision_task_context_line(task)
            row["requester_line"] = coordinator_decision_task_requester_line(task)
        elif task.task_type == TASK_SUPERVISOR:
            maybe_refresh_supervisor_proposal_task_record(task)
            row["display_title"] = supervisor_proposal_task_display_title(task)
            row["object_label"] = supervisor_proposal_task_object_label(task)
            row["context_line"] = supervisor_proposal_task_context_line(task)
            row["requester_line"] = supervisor_proposal_task_requester_line(task)
        elif task.task_type == TASK_SUPERVISOR_REVISION:
            maybe_refresh_supervisor_revision_task_record(task)
            row["display_title"] = supervisor_revision_task_display_title(task)
            row["object_label"] = supervisor_revision_task_object_label(task)
            row["context_line"] = supervisor_revision_task_context_line(task)
            row["requester_line"] = supervisor_revision_task_requester_line(task)
        elif task.task_type in (
            TASK_STUDENT_CORRECTION_LPC_REVIEW,
            TASK_STUDENT_CORRECTION_APPLY,
        ):
            maybe_refresh_student_correction_task_record(task)
            row["display_title"] = student_correction_task_display_title(task)
            row["object_label"] = student_correction_task_object_label(task)
            row["context_line"] = student_correction_task_context_line(task)
            row["details_line"] = student_correction_task_details_line(task)
            row["requester_line"] = student_correction_task_requester_line(task)
        tasks.append(row)
    return render(
        request,
        "final_year_projects/pending_tasks.html",
        {"tasks": tasks},
    )


def _level_coordinator_ids_by_level(template: FYPTemplate) -> dict[str, int | None]:
    assigned = {c.level: c.user_id for c in template.project_coordinators.all()}
    return {level: assigned.get(level) for level in ProjectCoordinatorLevel.values}


def _apply_level_coordinators(template: FYPTemplate, post_data) -> None:
    pending: list[tuple[str, int]] = []
    for level in ProjectCoordinatorLevel.values:
        uid = (post_data.get(f"coord_{level}") or "").strip()
        if uid.isdigit():
            user = User.objects.filter(pk=int(uid)).first()
            if user:
                perm.require_staff_user_matches_template_branch(user, template)
            pending.append((level, int(uid)))
    FYPTemplateProjectCoordinator.objects.filter(template=template).delete()
    for level, user_id in pending:
        FYPTemplateProjectCoordinator.objects.create(
            template=template, level=level, user_id=user_id
        )


def _apply_coord_panel(template: FYPTemplate, post_data):
    _apply_level_coordinators(template, post_data)
    if getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False):
        _apply_panel_members(template, post_data)


def _apply_panel_members(template: FYPTemplate, post_data):
    pending: list[tuple[str, int]] = []
    for level in ProjectCoordinatorLevel.values:
        for uid_raw in post_data.getlist(f"panel_users_{level}"):
            if str(uid_raw).strip().isdigit():
                user = User.objects.filter(pk=int(uid_raw)).first()
                if user:
                    perm.require_staff_user_matches_template_branch(user, template)
                pending.append((level, int(uid_raw)))
    for level in ProjectCoordinatorLevel.values:
        FYPTemplatePanelMember.objects.filter(template=template, level=level).delete()
    for level, user_id in pending:
        FYPTemplatePanelMember.objects.create(
            template=template,
            level=level,
            user_id=user_id,
        )


def _panel_ids_by_level(template: FYPTemplate) -> dict[str, list[int]]:
    out = {lv: [] for lv in ProjectCoordinatorLevel.values}
    for m in template.panel_memberships.all():
        out.setdefault(m.level, []).append(m.user_id)
    return out


def _panel_level_rows(template: FYPTemplate):
    coordinator_by_level = {c.level: c.user for c in template.project_coordinators.all()}
    panels_by_level = {lv: [] for lv in ProjectCoordinatorLevel.values}
    for m in template.panel_memberships.select_related("user").all():
        panels_by_level.setdefault(m.level, []).append(m.user)
    return [
        {
            "value": value,
            "label": label,
            "coordinator": coordinator_by_level.get(value),
            "panel_members": panels_by_level.get(value, []),
        }
        for value, label in ProjectCoordinatorLevel.choices
    ]


@login_required
@require_http_methods(["GET", "POST"])
def fyp_create(request):
    _guard_entry(request.user)
    if not perm.user_may_create_template(request.user):
        return HttpResponseForbidden("Only Program Coordinators may create FYP templates.")
    profile = getattr(request.user, "staff_profile", None)
    initial = {}
    if profile:
        initial = {
            "unit": profile.unit or "",
            "branch": profile.branch or "",
            "specialization": profile.specialization or "",
    }
    if request.method == "POST":
        form = FYPTemplateForm(request.POST, user=request.user, initial=initial)
        if form.is_valid():
            try:
                with transaction.atomic():
                    tpl = form.save(commit=False)
                    tpl.created_by = request.user
                    tpl.status = FYPTemplate.STATUS_DRAFT
                    tpl.save()
                    _apply_coord_panel(tpl, request.POST)
                panel_note = (
                    " and panel members"
                    if getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False)
                    else ""
                )
                messages.success(
                    request,
                    f"FYP template saved as draft. Use Edit settings to assign coordinators{panel_note}.",
                )
                log_fyp(request.user, "FYP_TEMPLATE_CREATED", "FYPTemplate", tpl.pk, after={"branch": tpl.branch, "unit": tpl.unit})
                return redirect("final_year_projects:detail", pk=tpl.pk)
            except IntegrityError:
                messages.error(
                    request,
                    "A template already exists for this unit, branch, specialization, academic year, and semester.",
                )
            except ValueError as exc:
                messages.error(request, str(exc))
    else:
        form = FYPTemplateForm(initial=initial, user=request.user)
    staff = _staff_for_fyp_setup(request.user)
    return render(
        request,
        "final_year_projects/create.html",
        {
            "form": form,
            "staff_users": staff,
            "levels": ProjectCoordinatorLevel.choices,
            "panel_ids_by_level": {lv: [] for lv in ProjectCoordinatorLevel.values},
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_specialization_level_coordinators(request, cycle_pk: int, template_pk: int):
    _guard_entry(request.user)
    cycle, template, denied = _get_scoped_cycle_template(request, cycle_pk, template_pk)
    if denied:
        return denied
    if not spec_dashboard.user_may_manage_level_project_coordinators(request.user, template):
        return HttpResponseForbidden("You cannot assign level project coordinators.")
    dashboard_url = reverse(
        "final_year_projects:specialization_dashboard",
        args=[cycle.pk, template.pk],
    )
    if request.method == "POST":
        before_levels = _level_coordinator_ids_by_level(template)
        try:
            _apply_level_coordinators(template, request.POST)
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect(dashboard_url)
        template.refresh_from_db()
        after_levels = _level_coordinator_ids_by_level(template)
        log_fyp(
            request.user,
            "FYP_LEVEL_COORDINATORS_UPDATED",
            "FYPTemplate",
            template.pk,
            before={"updated_levels": before_levels},
            after={
                "template_id": template.pk,
                "unit_cycle_id": cycle.pk,
                "specialization": template.specialization,
                "updated_levels": after_levels,
            },
        )
        messages.success(request, "Level project coordinators saved.")
        return redirect(dashboard_url)
    staff = _staff_for_fyp_setup(request.user)
    coord_by_level = {c.level: c.user_id for c in template.project_coordinators.all()}
    return render(
        request,
        "final_year_projects/level_coordinators_form.html",
        {
            "cycle": cycle,
            "template": template,
            "dashboard_title": spec_dashboard.specialization_dashboard_title(template),
            "dashboard_url": dashboard_url,
            "staff_users": staff,
            "levels": ProjectCoordinatorLevel.choices,
            "coord_by_level": coord_by_level,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_edit(request, pk: int):
    _guard_entry(request.user)
    template = get_object_or_404(FYPTemplate, pk=pk)
    if not request.user.is_superuser:
        return HttpResponseForbidden(
            "Legacy template setup is restricted to support administrators."
        )
    if not perm.user_may_edit_template_metadata(request.user, template):
        return HttpResponseForbidden("You cannot edit this template.")
    if request.method == "POST":
        form = FYPTemplateForm(request.POST, instance=template, user=request.user)
        if form.is_valid():
            form.save()
            try:
                _apply_coord_panel(template, request.POST)
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect("final_year_projects:edit", pk=template.pk)
            log_fyp(request.user, "FYP_TEMPLATE_UPDATED", "FYPTemplate", template.pk, after={})
            if perm.template_hou_package_approved(template):
                log_fyp(
                    request.user,
                    "FYP_APPROVED_PROPOSAL_CORRECTED",
                    "FYPTemplate",
                    template.pk,
                    after={"area": "template_settings"},
                )
            messages.success(request, "Template updated.")
            return redirect("final_year_projects:detail", pk=template.pk)
    else:
        form = FYPTemplateForm(instance=template, user=request.user)
    staff = _staff_for_fyp_setup(request.user)
    coord_by_level = {c.level: c.user_id for c in template.project_coordinators.all()}
    return render(
        request,
        "final_year_projects/edit.html",
        {
            "form": form,
            "template": template,
            "staff_users": staff,
            "levels": ProjectCoordinatorLevel.choices,
            "coord_by_level": coord_by_level,
            "panel_ids_by_level": _panel_ids_by_level(template),
        },
    )


@login_required
def fyp_detail(request, pk: int):
    _guard_entry(request.user)
    template = get_object_or_404(
        FYPTemplate.objects.select_related("created_by", "workflow").prefetch_related(
            "project_coordinators__user",
            "panel_memberships__user",
            Prefetch(
                "supervisor_assignments",
                queryset=FYPSupervisorAssignment.objects.select_related("supervisor").prefetch_related(
                    Prefetch(
                        "proposals",
                        queryset=FYPProposal.objects.prefetch_related(
                            Prefetch(
                                "panel_reviews",
                                queryset=FYPPanelReview.objects.select_related("panelist").order_by(
                                    "review_round", "panelist_id"
                                ),
                            ),
                            Prefetch(
                                "students",
                                queryset=FYPProposalStudent.objects.order_by("student_name", "pk"),
                            ),
                        ).order_by("slot"),
                    )
                ),
            ),
        ),
        pk=pk,
    )
    if not perm.user_may_view_template(request.user, template):
        return HttpResponseForbidden("You cannot view this template.")
    advanced = getattr(settings, "FYP_ENABLE_ADVANCED_WORKFLOW", False)
    sup_phase2 = getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False)
    _maybe_auto_lock(template)
    template.refresh_from_db()
    ctx = {
        "template": template,
        "can_edit": request.user.is_superuser,
        "show_post_approval_correction_notice": bool(
            getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False)
            and template.hou_approved_at
            and (
                request.user.is_superuser
                or perm.user_is_upc_for_template(request.user, template)
                or perm.user_is_program_coordinator_for_template(request.user, template)
            )
        ),
        "can_export": perm.user_may_export_docx(request.user, template),
        "phase3_proposals": [],
        "phase3_send_to_panel_ids": set(),
        "phase3_pending_panel_ids": set(),
    }
    if sup_phase2:
        manageable = _manageable_supervisor_levels(request.user, template)
        supervisor_level_rows = _supervisor_level_rows(template, manageable)
        draft_ids = set()
        if request.user.is_authenticated:
            for a in template.supervisor_assignments.all():
                if a.supervisor_id != request.user.id:
                    continue
                props_by_slot = {p.slot: p for p in a.proposals.all()}
                required = a.required_proposal_count
                if required > 0 and all(
                    props_by_slot.get(slot) is not None
                    and props_by_slot[slot].status == FYPProposal.STATUS_DRAFT
                    for slot in range(1, required + 1)
                ):
                    draft_ids.add(a.pk)
        vis_ids = set()
        for a in template.supervisor_assignments.all():
            if perm.user_may_view_proposal_summary_for_assignment(request.user, a):
                vis_ids.add(a.pk)
        ctx.update(
            {
                "supervisor_assignments_by_level": {
                    row["value"]: row["assignments"] for row in supervisor_level_rows
                },
                "supervisor_level_rows": supervisor_level_rows,
                "manageable_supervisor_levels": manageable,
                "supervisor_draft_assignment_ids": draft_ids,
                "fyp_visible_summary_assignment_ids": vis_ids,
                "staff_users": _staff_for_fyp_setup(request.user),
                "levels": ProjectCoordinatorLevel.choices,
            }
        )
    if advanced:
        proposals = list(
            FYPProposal.objects.filter(assignment__template=template)
            .select_related("assignment__supervisor")
            .order_by("assignment__level", "assignment__supervisor_id", "slot")
        )
        panel_reviews = {}
        for p in proposals:
            panel_reviews[p.pk] = list(p.panel_reviews.select_related("panelist").all())
        pending_panel_ids = set()
        if template.status == FYPTemplate.STATUS_OPEN:
            for p in proposals:
                if p.status not in (FYPProposal.STATUS_SUBMITTED, FYPProposal.STATUS_PENDING_PANEL):
                    continue
                if not perm.user_is_panel_member_for_level(
                    request.user, template, p.assignment.level
                ):
                    continue
                if not FYPPanelReview.objects.filter(
                    proposal=p, panelist=request.user, review_round=1
                ).exists():
                    pending_panel_ids.add(p.pk)
        ctx.update(
            {
                "proposals": proposals,
                "panel_reviews_by_proposal": panel_reviews,
                "pending_panel_ids": pending_panel_ids,
                "is_hou": perm.user_is_hou_for_template(request.user, template),
                "can_open": perm.user_may_open_template(request.user, template),
                "can_lock": perm.user_may_lock_template(request.user, template),
                "can_assign_supervisor": perm.user_may_assign_supervisors(request.user, template),
                "levels": ProjectCoordinatorLevel.choices,
                "staff_users": User.objects.filter(staff_profile__isnull=False)
                .select_related("staff_profile")
                .order_by("staff_profile__name")[:800],
            }
        )
    panel_phase3 = getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False) and sup_phase2
    phase3_props: list[FYPProposal] = []
    send_ids: set[int] = set()
    revise_ids: set[int] = set()
    phase3_pending_panel_ids: set[int] = set()
    if sup_phase2:
        for assignment in template.supervisor_assignments.all():
            phase3_props.extend(list(assignment.proposals.all()))
        phase3_props.sort(
            key=lambda p: (p.assignment.level, p.assignment.supervisor_id, p.slot)
        )
        if panel_phase3:
            send_ids = {
                p.pk for p in phase3_props if perm.user_may_send_proposal_to_panel_phase3(request.user, p)
            }
            revise_ids = {
                p.pk for p in phase3_props if perm.user_may_revise_proposal_phase3(request.user, p)
            }
            if template.status == FYPTemplate.STATUS_OPEN:
                for p in phase3_props:
                    if p.status != FYPProposal.STATUS_PANEL_REVIEW_PENDING:
                        continue
                    if not perm.user_is_panel_member_for_level(
                        request.user, template, p.assignment.level
                    ):
                        continue
                    rr = p.panel_review_round or 1
                    if not FYPPanelReview.objects.filter(
                        proposal=p, panelist=request.user, review_round=rr
                    ).exists():
                        phase3_pending_panel_ids.add(p.pk)
            ctx.update(
                {
                    "phase3_proposals": phase3_props,
                    "phase3_send_to_panel_ids": send_ids,
                    "phase3_pending_panel_ids": phase3_pending_panel_ids,
                }
            )
    st_asg = getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False)
    hou_ap = getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False)
    phase4_toggle_ids: set[int] = set()
    phase4_manage_student_ids: set[int] = set()
    if panel_phase3:
        props4 = ctx.get("phase3_proposals") or []
        for p in props4:
            if st_asg and perm.user_may_manage_students_on_proposal_phase4(request.user, p):
                phase4_manage_student_ids.add(p.pk)
            if hou_ap and perm.user_may_toggle_select_for_hou_phase4(request.user, p):
                phase4_toggle_ids.add(p.pk)
    ctx.update(
        workspace_display.build_proposal_workspace_context(
            user=request.user,
            template=template,
            send_to_panel_ids=send_ids,
            pending_panel_review_ids=phase3_pending_panel_ids,
            revise_proposal_ids=revise_ids,
            phase4_toggle_hou_ids=phase4_toggle_ids,
            phase4_manage_student_ids=phase4_manage_student_ids,
            hou_approval_enabled=hou_ap,
            student_assignment_enabled=st_asg,
            can_submit_hou_package=perm.user_may_submit_hou_package_phase4(request.user, template),
            can_review_hou_package=perm.user_may_review_hou_package_phase4(request.user, template),
        )
    )
    ctx.update(
        {
            "fyp_student_assignment": st_asg,
            "fyp_hou_approval": hou_ap,
            "phase4_proposal_toggle_hou_ids": phase4_toggle_ids,
            "phase4_proposal_manage_students_ids": phase4_manage_student_ids,
            "can_submit_hou_package": perm.user_may_submit_hou_package_phase4(request.user, template),
            "can_review_hou_package": perm.user_may_review_hou_package_phase4(request.user, template),
            "show_fyp_hou_queue_link": hou_ap and perm.user_is_hou_for_template(request.user, template),
            "panel_level_rows": _panel_level_rows(template),
        }
    )
    return render(request, "final_year_projects/detail.html", ctx)


@login_required
@require_POST
def fyp_open(request, pk: int):
    _guard_entry(request.user)
    require_fyp_advanced_workflow()
    template = get_object_or_404(FYPTemplate, pk=pk)
    if not perm.user_may_open_template(request.user, template):
        return HttpResponseForbidden("You cannot open this template.")
    services.open_template(template=template, user=request.user)
    messages.success(request, "Template is now open for proposals and reviews.")
    return redirect("final_year_projects:detail", pk=pk)


@login_required
@require_POST
def fyp_lock(request, pk: int):
    _guard_entry(request.user)
    require_fyp_advanced_workflow()
    template = get_object_or_404(FYPTemplate, pk=pk)
    if not perm.user_may_lock_template(request.user, template):
        return HttpResponseForbidden("You cannot lock this template.")
    reason = (request.POST.get("reason") or "").strip()
    services.lock_template(template=template, user=request.user, reason=reason)
    messages.success(request, "Template locked.")
    return redirect("final_year_projects:detail", pk=pk)


@login_required
@require_POST
def fyp_assign_supervisor(request, pk: int):
    _guard_entry(request.user)
    require_fyp_supervisor_proposals()
    template = get_object_or_404(FYPTemplate, pk=pk)
    if not perm.user_may_assign_supervisors(request.user, template):
        return HttpResponseForbidden("You cannot assign supervisors.")
    level = (request.POST.get("level") or "").strip()
    sup_id = (request.POST.get("supervisor_id") or "").strip()
    if level not in ProjectCoordinatorLevel.values or not sup_id.isdigit():
        messages.error(request, "Invalid supervisor assignment.")
        return redirect("final_year_projects:detail", pk=pk)
    if not perm.user_may_assign_supervisor_at_level(request.user, template, level):
        return HttpResponseForbidden("You cannot assign supervisors for this level.")
    sup = get_object_or_404(User, pk=int(sup_id))
    try:
        services.assign_supervisor(template=template, level=level, supervisor=sup, assigned_by=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        if request.POST.get("return_to") == "manage":
            return _redirect_supervisor_manage(template=template)
        return redirect("final_year_projects:detail", pk=pk)
    a = FYPSupervisorAssignment.objects.get(template=template, supervisor=sup)
    log_fyp(
        request.user,
        "FYP_SUPERVISOR_ASSIGNED",
        "FYPSupervisorAssignment",
        a.pk,
        after={"level": level, "supervisor_id": sup.pk, "template_id": template.pk},
    )
    messages.success(request, "Supervisor assigned.")
    if request.POST.get("return_to") == "manage":
        return _redirect_supervisor_manage(template=template)
    return redirect("final_year_projects:detail", pk=pk)


@login_required
@require_POST
def fyp_update_supervisor_proposal_count(request, pk: int):
    _guard_entry(request.user)
    require_fyp_supervisor_proposals()
    template = get_object_or_404(FYPTemplate, pk=pk)
    assignment_id = (request.POST.get("assignment_id") or "").strip()
    if not assignment_id.isdigit():
        messages.error(request, "Invalid supervisor assignment.")
        return _redirect_supervisor_manage(template=template)
    assignment = get_object_or_404(
        FYPSupervisorAssignment.objects.select_related("supervisor"),
        pk=int(assignment_id),
        template=template,
    )
    if not perm.user_may_update_supervisor_required_proposal_count(request.user, assignment):
        return HttpResponseForbidden("You cannot update the required proposal count for this supervisor.")
    form = SupervisorRequiredProposalCountForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter a valid required proposal count (1–10).")
        return _redirect_supervisor_manage(template=template)
    try:
        services.update_supervisor_required_proposal_count(
            assignment=assignment,
            new_count=form.cleaned_data["required_proposal_count"],
            actor=request.user,
        )
    except ValueError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, "Required proposal count updated.")
    return _redirect_supervisor_manage(template=template)


@login_required
@require_POST
def fyp_remove_supervisor(request, pk: int):
    _guard_entry(request.user)
    require_fyp_supervisor_proposals()
    template = get_object_or_404(FYPTemplate, pk=pk)
    sup_id = (request.POST.get("supervisor_id") or "").strip()
    if not sup_id.isdigit():
        messages.error(request, "Invalid request.")
        return redirect("final_year_projects:detail", pk=pk)
    a = FYPSupervisorAssignment.objects.filter(template=template, supervisor_id=int(sup_id)).first()
    if not a:
        messages.error(request, "Assignment not found.")
        return redirect("final_year_projects:detail", pk=pk)
    if not perm.user_may_assign_supervisor_at_level(request.user, template, a.level):
        return HttpResponseForbidden("You cannot remove this supervisor assignment.")
    aid = a.pk
    if services.remove_supervisor_assignment(template=template, supervisor_id=int(sup_id)):
        log_fyp(
            request.user,
            "FYP_SUPERVISOR_REMOVED",
            "FYPSupervisorAssignment",
            aid,
            after={"template_id": template.pk, "supervisor_id": int(sup_id)},
        )
        messages.success(request, "Supervisor assignment removed.")
    if request.POST.get("return_to") == "manage":
        return _redirect_supervisor_manage(template=template)
    return redirect("final_year_projects:detail", pk=pk)


def _redirect_supervisor_manage(*, template: FYPTemplate):
    if template.unit_cycle_id:
        return redirect(
            "final_year_projects:specialization_supervisor_manage",
            cycle_pk=template.unit_cycle_id,
            template_pk=template.pk,
        )
    return redirect("final_year_projects:supervisor_manage", pk=template.pk)


def _redirect_after_supervisor_proposal_submit(
    *,
    template: FYPTemplate,
    assignment: FYPSupervisorAssignment,
    user,
):
    if template.unit_cycle_id and perm.user_may_view_template(user, template):
        return redirect(
            "final_year_projects:specialization_proposals",
            cycle_pk=template.unit_cycle_id,
            template_pk=template.pk,
        )
    if template.unit_cycle_id:
        return redirect("final_year_projects:home")
    return redirect("final_year_projects:supervisor_proposals", assignment_id=assignment.pk)


def _render_supervisor_manage(request, template: FYPTemplate):
    if not perm.user_may_view_template(request.user, template):
        return HttpResponseForbidden("You cannot view this template.")
    levels_manage = _manageable_supervisor_levels(request.user, template)
    if not levels_manage:
        return HttpResponseForbidden("You cannot manage supervisor assignments for this template.")
    by_level = {lv: [] for lv in ProjectCoordinatorLevel.values}
    for a in template.supervisor_assignments.all():
        by_level.setdefault(a.level, []).append(a)
    staff = _staff_for_fyp_setup(request.user)
    if template.unit_cycle_id:
        proposals_back_url = reverse(
            "final_year_projects:specialization_proposals",
            args=[template.unit_cycle_id, template.pk],
        )
        proposals_back_label = "Back to proposals"
    else:
        proposals_back_url = reverse("final_year_projects:detail", args=[template.pk])
        proposals_back_label = "Back to template workspace"
    return render(
        request,
        "final_year_projects/supervisor_assignments.html",
        {
            "template": template,
            "supervisor_assignments_by_level": by_level,
            "levels": ProjectCoordinatorLevel.choices,
            "manageable_levels": levels_manage,
            "staff_users": staff,
            "proposals_back_url": proposals_back_url,
            "proposals_back_label": proposals_back_label,
        },
    )


@login_required
def fyp_specialization_supervisor_manage(request, cycle_pk: int, template_pk: int):
    _guard_entry(request.user)
    require_fyp_supervisor_proposals()
    cycle, template, denied = _get_scoped_cycle_template(request, cycle_pk, template_pk)
    if denied:
        return denied
    template = get_object_or_404(
        FYPTemplate.objects.prefetch_related(
            Prefetch(
                "supervisor_assignments",
                queryset=FYPSupervisorAssignment.objects.select_related("supervisor").prefetch_related(
                    Prefetch("proposals", queryset=FYPProposal.objects.order_by("slot"))
                ),
            ),
        ),
        pk=template.pk,
    )
    return _render_supervisor_manage(request, template)


@login_required
def fyp_supervisor_manage(request, pk: int):
    _guard_entry(request.user)
    require_fyp_supervisor_proposals()
    template = get_object_or_404(
        FYPTemplate.objects.prefetch_related(
            Prefetch(
                "supervisor_assignments",
                queryset=FYPSupervisorAssignment.objects.select_related("supervisor").prefetch_related(
                    Prefetch("proposals", queryset=FYPProposal.objects.order_by("slot"))
                ),
            ),
        ),
        pk=pk,
    )
    return _render_supervisor_manage(request, template)


def _proposal_slots_for_assignment(assignment: FYPSupervisorAssignment):
    services.ensure_proposal_slots_for_assignment(assignment)
    required = assignment.required_proposal_count
    props_by_slot = {
        p.slot: p
        for p in FYPProposal.objects.filter(assignment=assignment, slot__lte=required).order_by("slot")
    }
    rows = []
    for slot in range(1, required + 1):
        proposal = props_by_slot.get(slot)
        if proposal is None:
            return None
        rows.append(proposal)
    return rows


def _render_fyp_access_denied(request, message: str, *, status: int = 403):
    return render(
        request,
        "final_year_projects/access_denied.html",
        {"message": message},
        status=status,
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_supervisor_proposals(request, assignment_id: int):
    _guard_entry(request.user)
    require_fyp_supervisor_proposals()
    assignment = get_object_or_404(
        FYPSupervisorAssignment.objects.select_related("template").prefetch_related("proposals"),
        pk=assignment_id,
    )
    template = assignment.template
    if not perm.user_may_view_template(request.user, template):
        return _render_fyp_access_denied(request, "You cannot view this template.")
    if not perm.user_may_access_supervisor_proposal_form(request.user, assignment):
        return _render_fyp_access_denied(request, "You cannot access this proposal form.")
    proposals = services.supervisor_actionable_proposals_for_assignment(assignment)
    if proposals is None:
        return _render_fyp_access_denied(request, "Invalid proposal configuration.")
    if not proposals:
        return _render_fyp_access_denied(request, "No proposal slots are open for submission.")
    replacement_mode = (
        len(proposals) < assignment.required_proposal_count
        or services.assignment_needs_replacement_submission(assignment)
    )
    if request.method == "POST":
        slot_forms = [
            (proposal, FYPProposalForm(request.POST, instance=proposal, prefix=f"s{proposal.slot}"))
            for proposal in proposals
        ]
        if all(form.is_valid() for _, form in slot_forms):
            bypass = perm.user_may_bypass_fyp_proposal_deadline(request.user, template)
            submit_final = request.POST.get("submit_final") == "1"
            try:
                services.submit_supervisor_proposals_joint(
                    assignment=assignment,
                    user=request.user,
                    slots=[form.cleaned_data for _, form in slot_forms],
                    submit_final=submit_final,
                    bypass_deadline=bypass,
                )
            except ValueError as e:
                messages.error(request, str(e))
                return render(
                    request,
                    "final_year_projects/proposal_form.html",
                    _supervisor_proposal_form_context(
                        template=template,
                        assignment=assignment,
                        slot_forms=slot_forms,
                        replacement_mode=replacement_mode,
                    ),
                )
            if submit_final:
                log_fyp(
                    request.user,
                    "FYP_SUPERVISOR_PROPOSALS_SUBMITTED",
                    "FYPSupervisorAssignment",
                    assignment.pk,
                    after={
                        "template_id": template.pk,
                        "supervisor_id": assignment.supervisor_id,
                        "required_proposal_count": assignment.required_proposal_count,
                    },
                )
                messages.success(request, "Required proposals submitted.")
                return _redirect_after_supervisor_proposal_submit(
                    template=template, assignment=assignment, user=request.user
                )
            messages.success(request, "Draft saved.")
            return redirect("final_year_projects:supervisor_proposals", assignment_id=assignment_id)
    else:
        slot_forms = [
            (proposal, FYPProposalForm(instance=proposal, prefix=f"s{proposal.slot}"))
            for proposal in proposals
        ]
    return render(
        request,
        "final_year_projects/proposal_form.html",
        _supervisor_proposal_form_context(
            template=template,
            assignment=assignment,
            slot_forms=slot_forms,
            replacement_mode=replacement_mode,
        ),
    )


def _supervisor_proposal_form_context(*, template, assignment, slot_forms, replacement_mode: bool = False):
    cycle = template.unit_cycle
    back_url = ""
    back_label = "Back"
    if cycle:
        back_url = reverse(
            "final_year_projects:specialization_proposals",
            args=[cycle.pk, template.pk],
        )
        back_label = "Back to proposals"
    elif template.pk:
        back_url = reverse("final_year_projects:detail", args=[template.pk])
        back_label = "Back to template"
    editable_count = len(slot_forms)
    required = assignment.required_proposal_count
    return {
        "template": template,
        "phase2_assignment": assignment,
        "proposal_slot_forms": [{"proposal": p, "form": f} for p, f in slot_forms],
        "required_proposal_count": required,
        "editable_proposal_count": editable_count,
        "replacement_mode": replacement_mode,
        "proposal_back_url": back_url,
        "proposal_back_label": back_label,
        "proposal": None,
        "form": None,
    }


@login_required
@require_http_methods(["GET", "POST"])
def fyp_proposal_edit(request, pk: int):
    _guard_entry(request.user)
    require_fyp_advanced_workflow()
    proposal = get_object_or_404(FYPProposal.objects.select_related("assignment__template"), pk=pk)
    if not perm.user_may_submit_proposal(request.user, proposal):
        return HttpResponseForbidden("You cannot edit this proposal.")
    if request.method == "POST":
        form = FYPProposalForm(request.POST, instance=proposal)
        if form.is_valid() and request.POST.get("submit") == "1":
            services.submit_proposal(
                proposal=proposal, user=request.user, cleaned=form.cleaned_data
            )
            messages.success(request, "Proposal submitted for panel review.")
            return redirect("final_year_projects:detail", pk=proposal.assignment.template_id)
        if form.is_valid():
            form.save()
            messages.success(request, "Draft saved.")
            return redirect("final_year_projects:proposal_edit", pk=pk)
    else:
        form = FYPProposalForm(instance=proposal)
    return render(
        request,
        "final_year_projects/proposal_form.html",
        {"form": form, "proposal": proposal, "template": proposal.assignment.template},
    )


def _redirect_after_send_to_panel(*, proposal: FYPProposal):
    template = proposal.assignment.template
    cycle = template.unit_cycle
    if cycle:
        return redirect(
            "final_year_projects:specialization_proposals",
            cycle_pk=cycle.pk,
            template_pk=template.pk,
        )
    return redirect("final_year_projects:detail", pk=template.pk)


@login_required
@require_POST
def fyp_send_proposal_to_panel(request, pk: int):
    _guard_entry(request.user)
    require_fyp_panel_review()
    proposal = get_object_or_404(FYPProposal.objects.select_related("assignment__template"), pk=pk)
    if not perm.user_may_send_proposal_to_panel_phase3(request.user, proposal):
        return HttpResponseForbidden("You cannot send this proposal to the panel.")
    try:
        services.send_proposal_to_panel_phase3(proposal=proposal, actor=request.user)
    except ValueError as e:
        messages.error(request, str(e))
        return _redirect_after_send_to_panel(proposal=proposal)
    messages.success(request, "Proposal sent to panel.")
    return _redirect_after_send_to_panel(proposal=proposal)


def _redirect_after_proposal_revision(*, template: FYPTemplate, user):
    if template.unit_cycle_id and perm.user_may_view_template(user, template):
        return redirect(
            "final_year_projects:specialization_proposals",
            cycle_pk=template.unit_cycle_id,
            template_pk=template.pk,
        )
    return redirect("final_year_projects:detail", pk=template.pk)


@login_required
@require_http_methods(["GET", "POST"])
def fyp_proposal_revision(request, pk: int):
    _guard_entry(request.user)
    require_fyp_proposal_revision()
    proposal = get_object_or_404(
        FYPProposal.objects.select_related(
            "assignment__template",
            "assignment__template__unit_cycle",
            "assignment__supervisor__staff_profile",
        ).prefetch_related(
            "coordinator_reviews__decided_by__staff_profile",
            "coordinator_reviews__ai_review",
        ),
        pk=pk,
    )
    template = proposal.assignment.template
    if not perm.user_may_revise_proposal_phase3(request.user, proposal):
        return HttpResponseForbidden("You cannot revise this proposal.")
    from .task_display import build_supervisor_revision_page_context

    page_ctx = build_supervisor_revision_page_context(proposal)
    if request.method == "POST":
        form = FYPProposalForm(request.POST, instance=proposal)
        if form.is_valid():
            try:
                services.submit_proposal_revision_phase3(
                    proposal=proposal, user=request.user, cleaned=form.cleaned_data
                )
            except ValueError as e:
                messages.error(request, str(e))
                return redirect("final_year_projects:proposal_revision", pk=pk)
            messages.success(request, "Revision submitted.")
            return _redirect_after_proposal_revision(template=template, user=request.user)
    else:
        form = FYPProposalForm(instance=proposal)
    return render(
        request,
        "final_year_projects/proposal_revision_form.html",
        {
            "form": form,
            "proposal": proposal,
            "template": template,
            **page_ctx,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_panel_review(request, pk: int):
    _guard_entry(request.user)
    if getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False) and getattr(
        settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False
    ):
        require_fyp_panel_review()
        proposal = get_object_or_404(FYPProposal.objects.select_related("assignment__template"), pk=pk)
        if not perm.user_may_review_proposal_as_panel_phase3(request.user, proposal):
            return HttpResponseForbidden("You cannot review this proposal.")
        if request.method == "POST":
            form = PanelReviewFormPhase3(request.POST)
            if form.is_valid():
                try:
                    services.record_panel_review_phase3(
                        proposal=proposal,
                        panelist=request.user,
                        decision=form.cleaned_data["decision"],
                        justification=form.cleaned_data.get("justification") or "",
                    )
                except ValueError as e:
                    messages.error(request, str(e))
                    return redirect("final_year_projects:panel_review", pk=pk)
                messages.success(request, "Review recorded.")
                return redirect("final_year_projects:detail", pk=proposal.assignment.template_id)
        else:
            form = PanelReviewFormPhase3()
        return render(
            request,
            "final_year_projects/panel_review.html",
            {"form": form, "proposal": proposal, "template": proposal.assignment.template, "fyp_panel_phase3": True},
        )
    require_fyp_advanced_workflow()
    proposal = get_object_or_404(FYPProposal.objects.select_related("assignment__template"), pk=pk)
    if not perm.user_may_review_proposal_as_panel(request.user, proposal):
        return HttpResponseForbidden("You cannot review this proposal.")
    if request.method == "POST":
        form = PanelReviewForm(request.POST)
        if form.is_valid():
            try:
                services.record_panel_review(
                    proposal=proposal,
                    panelist=request.user,
                    decision=form.cleaned_data["decision"],
                    justification=form.cleaned_data.get("justification") or "",
                )
            except ValueError as e:
                messages.error(request, str(e))
                return redirect("final_year_projects:panel_review", pk=pk)
            messages.success(request, "Review recorded.")
            return redirect("final_year_projects:detail", pk=proposal.assignment.template_id)
    else:
        form = PanelReviewForm()
    return render(
        request,
        "final_year_projects/panel_review.html",
        {"form": form, "proposal": proposal, "template": proposal.assignment.template, "fyp_panel_phase3": False},
    )


@login_required
@require_POST
def fyp_queue_hou(request, pk: int):
    _guard_entry(request.user)
    require_fyp_advanced_workflow()
    proposal = get_object_or_404(FYPProposal.objects.select_related("assignment__template"), pk=pk)
    if not perm.user_may_flag_proposal_for_hou(request.user, proposal):
        return HttpResponseForbidden("You cannot queue this proposal for Head of Unit.")
    services.queue_proposal_for_hou(proposal=proposal, user=request.user)
    messages.success(request, "Proposal queued for Head of Unit.")
    return redirect("final_year_projects:detail", pk=proposal.assignment.template_id)


@login_required
@require_http_methods(["GET", "POST"])
def fyp_hou_decision(request, pk: int):
    _guard_entry(request.user)
    require_fyp_advanced_workflow()
    proposal = get_object_or_404(FYPProposal.objects.select_related("assignment__template"), pk=pk)
    if not perm.user_may_decide_hou_on_proposal(request.user, proposal):
        return HttpResponseForbidden("You cannot decide on this proposal.")
    if request.method == "POST":
        form = HoUDecisionForm(request.POST)
        if form.is_valid():
            services.hou_decide(
                proposal=proposal,
                user=request.user,
                approve=form.cleaned_data["action"] == "approve",
                justification=form.cleaned_data.get("justification") or "",
            )
            messages.success(request, "Decision recorded.")
            return redirect("final_year_projects:detail", pk=proposal.assignment.template_id)
    else:
        form = HoUDecisionForm()
    return render(
        request,
        "final_year_projects/hou_decision.html",
        {"form": form, "proposal": proposal, "template": proposal.assignment.template},
    )


@login_required
def fyp_export_docx(request, pk: int):
    _guard_entry(request.user)
    if not getattr(settings, "FYP_ENABLE_DOCX_EXPORT", False) and not getattr(
        settings, "FYP_ENABLE_ADVANCED_WORKFLOW", False
    ):
        raise Http404("Not found")
    template = get_object_or_404(
        FYPTemplate.objects.select_related("created_by").prefetch_related(
            "project_coordinators__user",
        ),
        pk=pk,
    )
    if not perm.user_may_export_docx(request.user, template):
        return HttpResponseForbidden("You cannot export this template.")
    try:
        data = services.build_approved_titles_docx_bytes(template)
    except FileNotFoundError:
        messages.error(
            request,
            "The approved titles Word template is not installed on the server. "
            "Place the official .docx under the configured path (see settings).",
        )
        return redirect("final_year_projects:detail", pk=pk)
    safe = f"FYP_Template_{template.pk}"
    resp = HttpResponse(
        data,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    resp["Content-Disposition"] = f'attachment; filename="{safe}.docx"'
    return resp


@login_required
@require_http_methods(["GET", "POST"])
def fyp_student_assignments(request, pk: int):
    _guard_entry(request.user)
    require_fyp_student_assignment()
    proposal = get_object_or_404(
        FYPProposal.objects.select_related(
            "assignment__template",
            "assignment__template__unit_cycle",
            "assignment__supervisor",
            "project_workspace",
        ),
        pk=pk,
    )
    template = proposal.assignment.template
    if not perm.user_may_view_student_assignments_phase4(request.user, proposal):
        if (
            getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False)
            and getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False)
            and proposal.status == FYPProposal.STATUS_PANEL_APPROVED
            and proposal.selected_for_hou
            and not perm.template_hou_package_approved(template)
        ):
            return HttpResponseForbidden(
                "Student assignment opens after Head of Unit approval."
            )
        return HttpResponseForbidden("You cannot view student assignments for this proposal.")
    can_manage = perm.user_may_manage_students_on_proposal_phase4(request.user, proposal)
    can_finalize = perm.user_may_finalize_student_group_workspace(request.user, proposal)
    can_request_correction = perm.user_may_create_student_correction_request(
        request.user, proposal
    )
    from apps.final_year_projects.models import FYPProjectWorkspace

    workspace = FYPProjectWorkspace.objects.filter(proposal_id=proposal.pk).first()
    workspace_exists = workspace is not None
    students = list(proposal.students.order_by("student_name", "pk"))
    draft_initial = [
        {
            "student_pk": s.pk,
            "student_id": s.student_id,
            "student_name": s.student_name,
        }
        for s in students
    ]
    group_formset = None
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "finalize_workspace":
            if not can_finalize and not can_manage:
                return HttpResponseForbidden(
                    "You cannot finalize the student group for this proposal."
                )
            try:
                created = services.finalize_student_group_and_create_workspace(
                    proposal=proposal, actor=request.user
                )
            except ValueError as e:
                messages.error(request, str(e))
                return redirect("final_year_projects:student_assignments", pk=proposal.pk)
            messages.success(request, "Workspace created.")
            return redirect(
                "final_year_projects:project_workspace_detail",
                workspace_pk=created.pk,
            )
        if not can_manage:
            return HttpResponseForbidden("Use a correction request to change student assignments.")
        post = request.POST.copy()
        if action == "add_row":
            try:
                total = int(post.get("group-TOTAL_FORMS", "1"))
            except ValueError:
                total = 1
            post["group-TOTAL_FORMS"] = str(total + 1)
            group_formset = build_draft_student_group_formset(proposal, post, extra=0)
        elif action == "save_group":
            group_formset = build_draft_student_group_formset(proposal, request.POST, extra=0)
            if group_formset.is_valid():
                rows = []
                for form in group_formset:
                    if not hasattr(form, "cleaned_data") or not form.cleaned_data:
                        continue
                    cd = form.cleaned_data
                    if cd.get("DELETE"):
                        if cd.get("student_pk"):
                            rows.append(
                                {
                                    "student_pk": cd["student_pk"],
                                    "student_id": "",
                                    "student_name": "",
                                    "delete": True,
                                }
                            )
                        continue
                    rows.append(
                        {
                            "student_pk": cd.get("student_pk"),
                            "student_id": cd.get("student_id") or "",
                            "student_name": cd.get("student_name") or "",
                            "delete": False,
                        }
                    )
                try:
                    services.save_draft_student_group(
                        proposal=proposal,
                        actor=request.user,
                        rows=rows,
                    )
                except ValueError as e:
                    messages.error(request, str(e))
                else:
                    messages.success(request, "Student group saved.")
                    return redirect("final_year_projects:student_assignments", pk=proposal.pk)
        else:
            return HttpResponseForbidden("Unknown action.")
    if group_formset is None:
        group_formset = build_draft_student_group_formset(
            proposal, initial=draft_initial, extra=1
        )
    cycle = template.unit_cycle
    if cycle:
        proposals_back_url = reverse(
            "final_year_projects:specialization_proposals",
            args=[cycle.pk, template.pk],
        )
        proposals_back_label = "Back to proposals"
        detail_back_url = reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[cycle.pk, template.pk, proposal.pk],
        )
    else:
        proposals_back_url = reverse("final_year_projects:detail", args=[template.pk])
        proposals_back_label = "Back to template workspace"
        detail_back_url = ""
    open_workspace_url = ""
    if workspace_exists and perm.user_may_open_proposal_workspace_primary(request.user, proposal):
        open_workspace_url = reverse(
            "final_year_projects:project_workspace_detail",
            args=[workspace.pk],
        )
    return render(
        request,
        "final_year_projects/student_assignments.html",
        {
            "template": template,
            "proposal": proposal,
            "students": students,
            "group_formset": group_formset,
            "can_manage": can_manage,
            "can_finalize": can_finalize,
            "can_request_correction": can_request_correction,
            "workspace_exists": workspace_exists,
            "open_workspace_url": open_workspace_url,
            "proposals_back_url": proposals_back_url,
            "proposals_back_label": proposals_back_label,
            "detail_back_url": detail_back_url,
            "cycle": cycle,
        },
    )


@login_required
@require_POST
def fyp_student_remove(request, pk: int, student_pk: int):
    _guard_entry(request.user)
    require_fyp_student_assignment()
    student = get_object_or_404(FYPProposalStudent.objects.select_related("proposal__assignment__template"), pk=student_pk, proposal_id=pk)
    proposal = student.proposal
    template = proposal.assignment.template
    if not perm.user_may_view_template(request.user, template):
        return HttpResponseForbidden("You cannot view this template.")
    if not perm.user_may_manage_students_on_proposal_phase4(request.user, proposal):
        return HttpResponseForbidden("Use a correction request to remove students after initial assignment.")
    try:
        services.remove_student_from_proposal_phase4(student=student, user=request.user)
    except ValueError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, "Student removed.")
    return redirect("final_year_projects:student_assignments", pk=pk)


@login_required
@require_POST
def fyp_proposal_toggle_hou(request, pk: int):
    _guard_entry(request.user)
    require_fyp_hou_approval()
    proposal = get_object_or_404(FYPProposal.objects.select_related("assignment__template"), pk=pk)
    template = proposal.assignment.template
    if not perm.user_may_view_template(request.user, template):
        return HttpResponseForbidden("You cannot view this template.")
    selected = (request.POST.get("selected") or "").strip() == "1"
    try:
        services.set_proposal_selected_for_hou_phase4(
            proposal=proposal, user=request.user, selected=selected
        )
    except ValueError as e:
        messages.error(request, str(e))
    else:
        messages.success(
            request,
            "Proposal included in Head of Unit package."
            if selected
            else "Proposal removed from Head of Unit package.",
        )
    return _hou_package_action_redirect(request, template)


@login_required
@require_POST
def fyp_submit_hou_package(request, pk: int):
    _guard_entry(request.user)
    require_fyp_hou_approval()
    template = get_object_or_404(FYPTemplate, pk=pk)
    if not perm.user_may_view_template(request.user, template):
        return HttpResponseForbidden("You cannot view this template.")
    try:
        services.submit_template_hou_package_phase4(template=template, user=request.user)
    except ValueError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, "Package submitted to Head of Unit.")
    return _hou_package_action_redirect(request, template)


@login_required
@require_http_methods(["GET", "POST"])
def fyp_hou_review(request, pk: int):
    _guard_entry(request.user)
    require_fyp_hou_approval()
    template = get_object_or_404(
        FYPTemplate.objects.select_related(
            "hou_submitted_by",
            "hou_submitted_by__staff_profile",
            "unit_cycle",
        ),
        pk=pk,
    )
    if not perm.user_may_view_template(request.user, template):
        return HttpResponseForbidden("You cannot view this template.")
    template = FYPTemplate.objects.get(pk=template.pk)
    can_act = perm.user_may_review_hou_package_phase4(request.user, template)
    from . import hou_package_services as hou_pkg
    from .models import (
        FYPHoUProposalDecision,
        FYPProposalCoordinatorReview,
        FYPProposalAIReview,
    )

    form = HoUPackageReturnForm()
    if request.method == "POST" and can_act:
        action = (request.POST.get("action") or "").strip()
        if action == "approve":
            try:
                services.hou_approve_package_phase4(template=template, user=request.user)
            except ValueError as e:
                messages.error(request, str(e))
            else:
                messages.success(request, "Package approved.")
                return redirect("final_year_projects:hou_review", pk=template.pk)
        elif action == "return":
            form = HoUPackageReturnForm(request.POST)
            if form.is_valid():
                try:
                    services.hou_return_package_phase4(
                        template=template,
                        user=request.user,
                        remarks=form.cleaned_data["remarks"],
                    )
                except ValueError as e:
                    messages.error(request, str(e))
                else:
                    messages.success(request, "Package returned to coordinators.")
                    return redirect("final_year_projects:hou_review", pk=template.pk)
        elif action in ("approve_proposal", "return_proposal"):
            try:
                proposal_pk = int(request.POST.get("proposal_id") or "0")
            except (TypeError, ValueError):
                proposal_pk = 0
            proposal = get_object_or_404(
                FYPProposal.objects.select_related("assignment__template"),
                pk=proposal_pk,
                assignment__template=template,
            )
            if action == "approve_proposal":
                try:
                    hou_pkg.hou_approve_proposal_phase4(
                        template=template,
                        proposal=proposal,
                        actor=request.user,
                    )
                except ValueError as e:
                    messages.error(request, str(e))
                else:
                    messages.success(request, "Proposal approved by Head of Unit.")
                    return redirect("final_year_projects:hou_review", pk=template.pk)
            else:
                remarks = (request.POST.get("remarks") or "").strip()
                if not remarks:
                    messages.error(request, "Remarks are required when returning a proposal.")
                else:
                    try:
                        hou_pkg.hou_return_proposal_phase4(
                            template=template,
                            proposal=proposal,
                            actor=request.user,
                            remarks=remarks,
                        )
                    except ValueError as e:
                        messages.error(request, str(e))
                    else:
                        messages.success(request, "Proposal returned for correction.")
                        next_url = (request.POST.get("next") or "").strip()
                        if next_url:
                            return redirect(next_url)
                        return redirect("final_year_projects:hou_review", pk=template.pk)
    cycle = template.unit_cycle
    dashboard_url = ""
    proposals_url = ""
    if cycle:
        dashboard_url = reverse(
            "final_year_projects:specialization_dashboard",
            args=[cycle.pk, template.pk],
        )
        proposals_url = reverse(
            "final_year_projects:specialization_proposals",
            args=[cycle.pk, template.pk],
        )
    template.refresh_from_db()
    can_act = perm.user_may_review_hou_package_phase4(request.user, template)
    from . import hou_review_display as hou_review_display

    selected_props = list(
        hou_pkg.proposals_in_hou_review_round(template)
        .select_related(
            "assignment__supervisor",
            "assignment__supervisor__staff_profile",
            "assignment__template",
        )
        .prefetch_related(
            Prefetch(
                "students",
                queryset=FYPProposalStudent.objects.order_by("student_name", "pk"),
            ),
            Prefetch(
                "coordinator_reviews",
                queryset=FYPProposalCoordinatorReview.objects.select_related(
                    "decided_by",
                    "decided_by__staff_profile",
                    "ai_review",
                ).order_by("-decided_at", "-pk"),
            ),
            Prefetch(
                "ai_reviews",
                queryset=FYPProposalAIReview.objects.order_by("-created_at"),
            ),
            Prefetch(
                "hou_proposal_decisions",
                queryset=FYPHoUProposalDecision.objects.filter(
                    template=template,
                    package_round=hou_pkg.current_hou_package_round(template),
                ).select_related("decided_by"),
            ),
        )
        .order_by("assignment__level", "assignment__supervisor_id", "slot")
    )
    review_ctx = hou_review_display.build_hou_review_page_context(
        template,
        selected_props,
        cycle=cycle,
        can_act=can_act,
    )
    return render(
        request,
        "final_year_projects/hou_review.html",
        {
            "template": template,
            "cycle": cycle,
            "dashboard_url": dashboard_url,
            "proposals_url": proposals_url,
            "return_form": form,
            **review_ctx,
        },
    )


@login_required
def fyp_hou_queue(request):
    _guard_entry(request.user)
    require_fyp_hou_approval()
    if not request.user.is_superuser and not user_effective_role_in(request.user, "HOU"):
        return HttpResponseForbidden("Only Heads of Unit can view this queue.")
    rows = [
        t
        for t in FYPTemplate.objects.filter(
            hou_package_state=FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU,
        ).order_by("-hou_submitted_at")[:200]
        if perm.user_may_review_hou_package_phase4(request.user, t)
    ]
    return render(request, "final_year_projects/hou_queue.html", {"templates": rows})


@login_required
def fyp_correction_queue(request):
    _guard_entry(request.user)
    require_fyp_student_assignment()
    require_fyp_hou_approval()
    if not perm.user_may_view_fyp_correction_pc_upc_queue(request.user):
        return HttpResponseForbidden("You cannot view correction requests.")
    pending_statuses = (FYPCorrectionRequestStatus.LEVEL_RECOMMENDED,)
    rows = [
        row
        for row in correction_services.correction_requests_for_pc_upc_qs(request.user)
        if row.status in pending_statuses
    ]
    return render(
        request,
        "final_year_projects/correction_queue.html",
        {"requests": rows, "queue_kind": "pc_upc"},
    )


@login_required
def fyp_correction_level_queue(request):
    _guard_entry(request.user)
    require_fyp_student_assignment()
    require_fyp_hou_approval()
    if not perm.user_may_view_fyp_correction_level_queue(request.user):
        return HttpResponseForbidden("You cannot view level correction requests.")
    rows = [
        row
        for row in correction_services.correction_requests_for_level_coordinator_qs(request.user)
        if row.status == FYPCorrectionRequestStatus.REQUESTED
    ]
    return render(
        request,
        "final_year_projects/correction_queue.html",
        {"requests": rows, "queue_kind": "level"},
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_correction_detail(request, pk: int):
    _guard_entry(request.user)
    require_fyp_student_assignment()
    require_fyp_hou_approval()
    req = get_object_or_404(
        FYPCorrectionRequest.objects.select_related(
            "template", "proposal", "student", "requested_by", "level_reviewed_by"
        ).prefetch_related("items__existing_student"),
        pk=pk,
    )
    template = req.template
    if not perm.user_may_view_template(request.user, template):
        return HttpResponseForbidden("You cannot view this correction request.")
    can_level_review = perm.user_may_review_fyp_correction_at_level(request.user, req)
    is_student_correction = req.request_type == FYPCorrectionRequestType.STUDENT_CORRECTION
    can_apply = perm.user_may_apply_fyp_correction(request.user, req) and req.status in (
        FYPCorrectionRequestStatus.LEVEL_RECOMMENDED,
    )
    can_cancel = req.requested_by_id == request.user.id and req.status in (
        FYPCorrectionRequestStatus.REQUESTED,
        FYPCorrectionRequestStatus.RETURNED,
    )
    notes_form = FYPCorrectionReviewNotesForm()
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        notes_form = FYPCorrectionReviewNotesForm(request.POST)
        try:
            if is_student_correction and can_level_review and action in {
                "accept_and_apply",
                "reject",
                "return",
            }:
                correction_services.level_review_correction_request(
                    request_obj=req,
                    user=request.user,
                    action=action,
                    notes=notes_form.cleaned_data.get("notes", "") if notes_form.is_valid() else "",
                )
                if action == "accept_and_apply":
                    messages.success(request, "Correction accepted and applied.")
                elif action == "reject":
                    messages.success(request, "Correction request rejected.")
                else:
                    messages.success(request, "Correction request returned for clarification.")
            elif action in {"recommend", "not_recommend", "return"}:
                if is_student_correction:
                    return HttpResponseForbidden("Use Accept and apply, Reject, or Return for student corrections.")
                if not can_level_review:
                    return HttpResponseForbidden("You cannot review this request.")
                correction_services.level_review_correction_request(
                    request_obj=req,
                    user=request.user,
                    action=action,
                    notes=notes_form.cleaned_data.get("notes", "") if notes_form.is_valid() else "",
                )
                messages.success(request, "Level review recorded.")
            elif action == "apply":
                if not can_apply:
                    return HttpResponseForbidden("You cannot apply this correction.")
                correction_services.apply_correction_request(
                    request_obj=req,
                    user=request.user,
                    notes=notes_form.cleaned_data.get("notes", "") if notes_form.is_valid() else "",
                )
                messages.success(request, "Correction applied.")
            elif action == "reject":
                if not can_apply:
                    return HttpResponseForbidden("You cannot reject this correction.")
                correction_services.reject_correction_request(
                    request_obj=req,
                    user=request.user,
                    notes=notes_form.cleaned_data.get("notes", "") if notes_form.is_valid() else "",
                )
                messages.success(request, "Correction request rejected.")
            elif action == "cancel":
                if not can_cancel:
                    return HttpResponseForbidden("You cannot cancel this request.")
                correction_services.cancel_correction_request(request_obj=req, user=request.user)
                messages.success(request, "Correction request cancelled.")
            elif action == "resubmit":
                if req.requested_by_id != request.user.id:
                    return HttpResponseForbidden("You cannot resubmit this request.")
                if not notes_form.is_valid():
                    raise ValueError("Please provide an updated reason.")
                correction_services.resubmit_correction_request(
                    request_obj=req,
                    user=request.user,
                    reason=notes_form.cleaned_data["notes"] or req.reason,
                )
                messages.success(request, "Correction request resubmitted.")
            else:
                messages.error(request, "Unknown action.")
                return redirect("final_year_projects:correction_detail", pk=req.pk)
        except ValueError as e:
            messages.error(request, str(e))
        else:
            return redirect("final_year_projects:correction_detail", pk=req.pk)
    proposal = req.proposal
    cycle = template.unit_cycle
    assignment = proposal.assignment if proposal else None
    level_display = assignment.get_level_display() if assignment else req.get_level_display()
    specialization = template.specialization or ""
    cycle_display_name = cycle.display_name if cycle else ""
    context_parts = [p for p in (specialization, level_display, cycle_display_name) if p]
    correction_context_line = " · ".join(context_parts)
    proposals_back_url = ""
    proposals_back_label = "Back to proposals"
    detail_back_url = ""
    manage_students_url = ""
    if cycle and proposal:
        proposals_back_url = reverse(
            "final_year_projects:specialization_proposals",
            args=[cycle.pk, template.pk],
        )
        detail_back_url = reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[cycle.pk, template.pk, proposal.pk],
        )
        manage_students_url = reverse(
            "final_year_projects:student_assignments", args=[proposal.pk]
        )
    return render(
        request,
        "final_year_projects/correction_detail.html",
        {
            "correction_request": req,
            "template": template,
            "proposal": proposal,
            "requested_change_rows": correction_services.build_correction_items_display(req),
            "can_level_review": can_level_review,
            "can_apply": can_apply,
            "can_cancel": can_cancel,
            "is_student_correction": is_student_correction,
            "notes_form": notes_form,
            "correction_context_line": correction_context_line,
            "proposals_back_url": proposals_back_url,
            "proposals_back_label": proposals_back_label,
            "detail_back_url": detail_back_url,
            "manage_students_url": manage_students_url,
            "cycle": cycle,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def fyp_request_student_correction(request, pk: int):
    _guard_entry(request.user)
    require_fyp_student_assignment()
    require_fyp_hou_approval()
    proposal = get_object_or_404(
        FYPProposal.objects.select_related(
            "assignment__template",
            "assignment__template__unit_cycle",
            "assignment__supervisor",
        ),
        pk=pk,
    )
    template = proposal.assignment.template
    if not perm.user_may_create_student_correction_request(request.user, proposal):
        return HttpResponseForbidden("You cannot request a student correction for this proposal.")
    students = list(proposal.students.order_by("student_name", "pk"))
    students_for_editor = [
        {"pk": s.pk, "student_id": s.student_id, "student_name": s.student_name}
        for s in students
    ]
    reason_form = FYPStudentCorrectionReasonForm()
    item_formset = build_student_correction_item_formset(proposal, extra=0)
    manual_formset = build_student_correction_item_formset(proposal, extra=1, prefix="manual")

    def _collect_correction_items(formset):
        items = []
        for form in formset:
            if not hasattr(form, "cleaned_data") or not form.cleaned_data:
                continue
            if form.cleaned_data.get("DELETE"):
                continue
            if not form.cleaned_data.get("operation"):
                continue
            items.append(
                {
                    "operation": form.cleaned_data["operation"],
                    "existing_student": form.cleaned_data.get("student"),
                    "proposed_student_id": form.cleaned_data.get("student_id") or "",
                    "proposed_student_name": form.cleaned_data.get("student_name") or "",
                    "note": form.cleaned_data.get("note") or "",
                }
            )
        return items

    if request.method == "POST":
        reason_form = FYPStudentCorrectionReasonForm(request.POST)
        item_formset = build_student_correction_item_formset(proposal, request.POST, extra=0)
        manual_formset = build_student_correction_item_formset(
            proposal, request.POST, extra=0, prefix="manual"
        )
        try:
            total_main = int(request.POST.get("form-TOTAL_FORMS", "0"))
        except ValueError:
            total_main = 0
        try:
            total_manual = int(request.POST.get("manual-TOTAL_FORMS", "0"))
        except ValueError:
            total_manual = 0
        items = []
        main_valid = True
        manual_valid = True
        if total_main > 0:
            main_valid = item_formset.is_valid()
            if main_valid:
                items = _collect_correction_items(item_formset)
        if not items and total_manual > 0:
            manual_valid = manual_formset.is_valid()
            if manual_valid:
                items = _collect_correction_items(manual_formset)
        if reason_form.is_valid() and items and (main_valid or manual_valid):
            try:
                req = correction_services.create_student_correction_request_with_items(
                    proposal=proposal,
                    user=request.user,
                    reason=reason_form.cleaned_data["reason"],
                    items=items,
                )
            except ValueError as e:
                messages.error(request, str(e))
            else:
                messages.success(request, "Correction request submitted.")
                return redirect("final_year_projects:correction_detail", pk=req.pk)
    cycle = template.unit_cycle
    if cycle:
        proposals_back_url = reverse(
            "final_year_projects:specialization_proposals",
            args=[cycle.pk, template.pk],
        )
        proposals_back_label = "Back to proposals"
        detail_back_url = reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[cycle.pk, template.pk, proposal.pk],
        )
    else:
        proposals_back_url = reverse("final_year_projects:detail", args=[template.pk])
        proposals_back_label = "Back to specialization"
        detail_back_url = ""
    return render(
        request,
        "final_year_projects/request_student_correction.html",
        {
            "template": template,
            "proposal": proposal,
            "reason_form": reason_form,
            "item_formset": item_formset,
            "manual_formset": manual_formset,
            "students": students,
            "students_for_editor": students_for_editor,
            "proposals_back_url": proposals_back_url,
            "proposals_back_label": proposals_back_label,
            "detail_back_url": detail_back_url,
            "cycle": cycle,
        },
    )
