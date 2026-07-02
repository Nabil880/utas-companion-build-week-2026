from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from urllib.parse import parse_qsl, urlencode
from django.views.decorators.http import require_GET, require_POST
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.role_policy import (
    user_may_manage_advising_policy,
    user_may_run_advisory_audit,
    user_may_use_advising,
    user_may_view_advising_actions,
)
from apps.accounts.role_resolution import user_effective_role_in
from apps.accounts.staff_org import specialization_dropdown_choices_for_unit, resolve_unit_for_org_chart, UNITS_BY_DEPARTMENT
from apps.catalog.models import Course

from .access import (
    actions_for_user,
    can_manage_action,
    personal_students_for_user,
    projection_runs_for_user,
    students_for_user,
    user_has_broad_advising_scope,
)
from .advisory_form_docx import (
    get_existing_final_official_form_docx,
    get_existing_official_form_docx,
    is_advisory_form_docx_eligible,
    is_final_advisory_form_docx_eligible,
)
from .advisory_form_public_sign import can_create_public_sign_link, get_active_public_sign_token
from .advisory_form_registry import form_key_for_action
from .advisory_form_services import is_official_form_action
from .advisory_form_views import official_forms_workspace_context
from .cgpa_calculator import build_cgpa_calculator_context
from .dashboard_services import build_dashboard_summary, decorate_student_dashboard, filter_students, get_filter_choices
from .forms import (
    AdvisingActionAttachmentForm,
    AdvisingActionForm,
    AdvisingActionStatusForm,
    AdvisingAdvisorNoteForm,
    AdvisingImportFreshnessForm,
    AdvisingSimulationForm,
    CourseAdvisingMetaForm,
    CurriculumPlanCourseForm,
    CurriculumPlanForm,
    PolicyCloneForm,
    PolicyPublishForm,
    ProjectionManualCoursePickForm,
    ProjectionOverrideForm,
    ProjectionReviewForm,
    RegistrarProjectionRequestForm,
    ProjectionSettingsForm,
    UnitProjectionSettingsForm,
    RuleValueForm,
)
from .evaluation_persistence import evaluate_student_profile, get_latest_evaluation_run, is_evaluation_stale
from .models import (
    AdvisingAction,
    AdvisingAdvisorNote,
    AdvisingImportBatch,
    AdvisingStudentProfile,
    CourseAdvisingMeta,
    CurriculumPlan,
    CurriculumPlanCourse,
    PolicyPackVersion,
    ProjectionRun,
    ProjectionRunSubmission,
    ProjectionSettings,
    RegistrarProjectionRequest,
    RuleAuditLog,
    RuleGroup,
    RuleValue,
    StudentProjection,
    UnitProjectionSettings,
)
from .policy_registry import DEFAULT_POLICY_PACK_CODE, RULE_GROUP_REGISTRY
from .policy_services import (
    archive_policy_version,
    clone_policy_version,
    ensure_course_advising_meta,
    get_active_policy_version,
    get_curriculum_plan,
    get_group_counts,
    get_policy_pack,
    get_rule_group_bundle,
    log_policy_audit,
    publish_policy_version,
    serialize_rule_value,
    upsert_rule_value_from_cleaned_data,
)
from .import_settings import (
    describe_effective_anchor_for_display,
    describe_gap_for_display,
    get_or_create_default_import_settings,
)
from .services import enqueue_profile_analysis_tasks, import_transcript_zip
from .projection_pdf_reports import build_advisor_matrix_pdf_bytes, build_registrar_demand_pdf_bytes
from .projection_review_presentation import (
    build_projection_matrix_presentation,
    build_projection_run_student_cards,
    build_registrar_demand_rows,
    load_run_review_projections,
)
from .projection_services import (
    aggregate_projection_run,
    apply_projection_override,
    enrich_projection_for_display,
    export_projection_run_aggregated_xlsx,
    export_projection_run_detailed_xlsx,
    export_projection_run_matrix_xlsx,
    export_projection_run_registrar_aggregate_xlsx,
    generate_projection_run,
    get_projection_run_for_advisor,
    get_projection_settings,
    latest_projection_run_for_advisor,
    mark_projection_staleness,
    merged_current_registration_rows_for_profile,
    projection_dashboard_engine_context,
    projection_submission_context,
    current_projection_context_for_user,
    projection_request_scope_for_user,
    projection_request_summary_rows,
    registrar_projection_requests_for_user,
    registrar_projection_submissions_for_user,
    run_dashboard_summary,
    accept_projection_submission,
    return_projection_submission,
    run_is_accepted_submission,
    refresh_submission_snapshot,
    submit_projection_run_to_active_request,
    update_projection_review_status,
)
from .action_services import (
    attach_uploaded_file,
    change_action_status,
    create_or_update_action,
    generate_action_record_document,
    get_student_actions,
)
from .ai_services import generate_action_draft, generate_projection_commentary, mark_student_ai_outputs_stale
from .workspace_services import get_student_workspace


def _guard(user):
    if not user_may_use_advising(user):
        raise PermissionDenied("You do not have access to Advising.")


def _guard_policy_manager(user):
    if not user_may_manage_advising_policy(user):
        raise PermissionDenied("You do not have access to manage advising policy.")


def _guard_action_viewer(user):
    if not (user_may_view_advising_actions(user) or user_may_use_advising(user)):
        raise PermissionDenied("You do not have access to advising actions.")


def _decorate_student(student):
    from .ai_jobs import advising_job_status_label, latest_advising_ai_job

    summary = student.transcript_summary_json or {}
    analysis = student.analysis_json or {}
    job = latest_advising_ai_job(student)
    student.display_latest_semester = summary.get("latest_semester") or "Latest semester —"
    student.display_gender = summary.get("gender") or "—"
    student.display_birth_date = summary.get("birth_date") or "—"
    student.display_meeting_priority = analysis.get("meeting_priority") or "Review"
    if job and job.status in {
        job.Status.QUEUED,
        job.Status.RUNNING,
        job.Status.FAILED,
    }:
        student.display_analysis_summary = advising_job_status_label(job, profile_status=student.analysis_status)
    elif student.analysis_status in {"QUEUED", "PENDING", "RUNNING"}:
        student.display_analysis_summary = advising_job_status_label(None, profile_status=student.analysis_status)
    elif student.analysis_status == "STALE":
        student.display_analysis_summary = "AI advisory insight needs refresh because the advising data changed."
    elif student.analysis_status == "ERROR":
        student.display_analysis_summary = advising_job_status_label(job, profile_status=student.analysis_status)
    elif student.analysis_status == "NOT_CONFIGURED":
        student.display_analysis_summary = "AI advising analysis is not configured for this environment."
    else:
        student.display_analysis_summary = analysis.get("insight_summary") or analysis.get("summary") or "AI advisory insight is not available yet."
    student.display_ai_privacy_note = "Student identifiers are removed before AI analysis."
    student.display_ai_strengths = analysis.get("strengths") or []
    student.display_ai_focus_areas = analysis.get("focus_areas") or []
    student.display_ai_trend_notes = analysis.get("trend_notes") or []
    student.display_ai_rule_explanations_intro = analysis.get("rule_explanations_intro") or ""
    student.display_ai_rule_explanations = analysis.get("rule_explanations") or []
    student.display_ai_talking_points = analysis.get("advisor_talking_points") or []
    student.display_ai_student_draft = analysis.get("student_friendly_explanation") or ""
    student.display_ai_tone_note = analysis.get("tone_note") or ""
    if student.analysis_ran_at:
        student.display_ai_generated_at = timezone.localtime(student.analysis_ran_at).strftime("%d %b %Y, %I:%M %p").replace(", 0", ", ")
    else:
        student.display_ai_generated_at = ""
    return student


def _rule_value_initial(group_code, value):
    initial = dict(value.json_value or {})
    for field in RULE_GROUP_REGISTRY[group_code]["fields"]:
        if field["type"] == "tri_boolean":
            field_value = initial.get(field["name"])
            if field_value is True:
                initial[field["name"]] = "true"
            elif field_value is False:
                initial[field["name"]] = "false"
            else:
                initial[field["name"]] = ""
    initial.update(
        {
            "active": value.active,
            "needs_review": value.needs_review,
            "display_order": value.display_order,
            "note": value.note,
        }
    )
    return initial


def _student_status_payload(student):
    from .ai_jobs import latest_advising_ai_job, safe_job_status_dict

    _decorate_student(student)
    analysis = student.analysis_json or {}
    job = latest_advising_ai_job(student)
    job_fields = safe_job_status_dict(job, profile_status=student.analysis_status)
    return {
        "id": student.pk,
        "analysis_status": student.analysis_status,
        "summary": job_fields.get("status_label") or student.display_analysis_summary,
        **job_fields,
        "meeting_priority": student.display_meeting_priority,
        "latest_semester": student.display_latest_semester,
        "strengths": student.display_ai_strengths,
        "focus_areas": student.display_ai_focus_areas,
        "trend_notes": student.display_ai_trend_notes,
        "rule_explanations": student.display_ai_rule_explanations,
        "talking_points": student.display_ai_talking_points,
        "student_draft": student.display_ai_student_draft,
        "strength_label": analysis.get("strength_label") or "Unknown",
        "focus_label": analysis.get("focus_label") or "General Review",
        "trend_label": analysis.get("trend_label") or "",
        "attention_label": analysis.get("attention_label") or student.display_meeting_priority,
        "is_on_probation": student.is_on_probation,
        "probation_label": student.probation_label or "—",
        "cgpa": str(student.cumulative_gpa) if student.cumulative_gpa is not None else "—",
        "sem_gpa": str(student.semester_gpa) if student.semester_gpa is not None else "—",
        "level": student.level or "—",
        "gender": student.display_gender,
        "birth_date": student.display_birth_date,
    }


def _decorate_evaluation(student):
    run = get_latest_evaluation_run(student=student)
    if is_evaluation_stale(student=student):
        run, evaluation = evaluate_student_profile(student=student, persist=True)
    elif run:
        evaluation = {
            "overall_status": run.overall_status,
            "top_issues": run.top_issues,
            "top_recommendations": run.top_recommendations,
            "items": list(run.items.all()),
        }
    else:
        run, evaluation = evaluate_student_profile(student=student, persist=True)

    if not run:
        student.display_overall_advising_status = "NEEDS_REVIEW"
        student.display_evaluation_items = []
        student.display_top_issues = []
        student.display_top_recommendations = []
        student.display_evaluation_generated_at = ""
        student.display_evaluation_is_stale = True
        return student

    student.display_overall_advising_status = run.overall_status
    student.display_top_issues = run.top_issues
    student.display_top_recommendations = run.top_recommendations
    student.display_evaluation_items = list(run.items.all())
    student.display_evaluation_generated_at = timezone.localtime(run.evaluated_at).strftime("%d %b %Y, %I:%M %p").replace(", 0", ", ")
    student.display_evaluation_is_stale = is_evaluation_stale(student=student)
    return student


@login_required
def advising_list(request):
    _guard(request.user)
    if request.method == "POST":
        uploaded_file = request.FILES.get("transcript_zip")
        if not uploaded_file:
            messages.error(request, "Choose a ZIP file of transcripts.")
            return redirect("advising_list")
        if not uploaded_file.name.lower().endswith(".zip"):
            messages.error(request, "Upload a .zip file.")
            return redirect("advising_list")
        try:
            batch = import_transcript_zip(uploaded_file=uploaded_file, user=request.user)
            summary = batch.summary_json or {}
            warning_count = int(summary.get("warning_count") or 0)
            skipped_count = int(summary.get("skipped_count") or 0)
            suffix = ""
            if warning_count or skipped_count:
                suffix = f" {warning_count} warning(s), {skipped_count} skipped file(s)."
            dup_n = int(summary.get("unchanged_duplicate_count") or 0)
            rej_n = int(summary.get("rejected_semester_count") or 0)
            if dup_n:
                suffix += f" {dup_n} file(s) unchanged (same PDF as on record; no AI re-run)."
            if rej_n:
                suffix += f" {rej_n} file(s) rejected (transcript too old or semester not in catalog)."
            not_roster_n = int(summary.get("rejected_not_on_advisee_roster_count") or 0)
            if not_roster_n:
                suffix += f" {not_roster_n} file(s) skipped (student not on My Advisee report)."
            tt = summary.get("timetable") or {}
            if int(tt.get("profiles_updated") or 0):
                suffix += f" Timetable: {tt['profiles_updated']} advisee(s) current registrations updated."
            messages.success(
                request,
                f"Transcript ZIP processed. Imported {summary.get('imported', 0)} and updated {summary.get('updated', 0)} student profiles.{suffix}"
            )
            queued = int(summary.get("queued_profile_count") or 0)
            if queued and not getattr(settings, "ADVISING_ANALYSIS_SYNCHRONOUS_ON_IMPORT", False):
                messages.info(
                    request,
                    "AI insight was queued for a background worker. If cards stay on “pending”, run Celery with Redis or set ADVISING_ANALYSIS_SYNCHRONOUS_ON_IMPORT=1 for this environment.",
                )
        except Exception as exc:
            messages.error(request, str(exc))
            return redirect("advising_list")
        return HttpResponseRedirect(f"{reverse('advising_list')}?import_done=1")

    all_students = list(
        personal_students_for_user(request.user).select_related(
            "latest_transcript_artifact",
            "latest_import_batch",
        ).order_by("student_name", "student_id")
    )
    for student in all_students:
        _decorate_student(student)
        _decorate_evaluation(student)
        decorate_student_dashboard(student)
    filters = {
        "q": request.GET.get("q", ""),
        "specialization": request.GET.get("specialization", ""),
        "level": request.GET.get("level", ""),
        "eligibility_status": request.GET.get("eligibility_status", ""),
        "probation": request.GET.get("probation", ""),
        "missing_english": request.GET.get("missing_english", ""),
        "at_risk": request.GET.get("at_risk", ""),
        "projection_status": request.GET.get("projection_status", ""),
        "unresolved_warnings": request.GET.get("unresolved_warnings", ""),
    }
    students = filter_students(all_students, filters)
    latest_batch = AdvisingImportBatch.objects.filter(created_by=request.user).select_related("created_by").first()
    active_policy_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
    needs_review_count = (
        RuleValue.objects.filter(policy_version=active_policy_version, needs_review=True).count()
        if active_policy_version
        else 0
    )
    summary = build_dashboard_summary(all_students)
    filter_choices = get_filter_choices(all_students)
    template_ctx = {
        "students": students,
        "all_students_count": len(all_students),
        "dashboard_summary": summary,
        "filters": filters,
        "filter_choices": filter_choices,
        "latest_batch": latest_batch,
        "can_manage_policy": user_may_manage_advising_policy(request.user),
        "can_run_advisory_audit": user_may_run_advisory_audit(request.user),
        "can_view_cohort_overview": user_has_broad_advising_scope(request.user),
        "active_policy_version": active_policy_version,
        "policy_needs_review_count": needs_review_count,
    }
    if request.user.is_superuser:
        imp = get_or_create_default_import_settings()
        template_ctx["import_anchor_description"] = describe_effective_anchor_for_display()
        template_ctx["import_gap_description"] = describe_gap_for_display()
        template_ctx["import_anchor_initial"] = imp.transcript_anchor_term_label
        template_ctx["import_gap_initial"] = "" if imp.max_semester_gap is None else str(imp.max_semester_gap)
        template_ctx["import_gap_env_default"] = getattr(settings, "ADVISING_IMPORT_MAX_SEMESTER_GAP", 12)
    response = render(request, "advising/list.html", template_ctx)
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
@require_POST
def advising_import_anchor_settings(request):
    if not request.user.is_superuser:
        raise PermissionDenied("Only superusers can change transcript import settings.")
    settings_obj = get_or_create_default_import_settings()
    action = request.POST.get("action") or "save"
    if action in ("clear", "clear_pivot"):
        settings_obj.transcript_anchor_term_label = ""
        settings_obj.updated_by = request.user
        settings_obj.save(update_fields=["transcript_anchor_term_label", "updated_by", "updated_at"])
        messages.success(
            request,
            "Fixed pivot cleared. Transcript imports use the automatic calendar-year anchor.",
        )
        return redirect("advising_list")
    if action == "clear_gap":
        settings_obj.max_semester_gap = None
        settings_obj.updated_by = request.user
        settings_obj.save(update_fields=["max_semester_gap", "updated_by", "updated_at"])
        messages.success(
            request,
            "Semester gap cleared. Imports use ADVISING_IMPORT_MAX_SEMESTER_GAP from the environment.",
        )
        return redirect("advising_list")

    form = AdvisingImportFreshnessForm(request.POST)
    if not form.is_valid():
        err = " ".join(" ".join(errs) for errs in form.errors.values())
        messages.error(request, err or "Could not save transcript import settings.")
        return redirect("advising_list")
    settings_obj.transcript_anchor_term_label = form.cleaned_data.get("transcript_anchor_term_label") or ""
    settings_obj.max_semester_gap = form.cleaned_data.get("max_semester_gap")
    settings_obj.updated_by = request.user
    settings_obj.save(
        update_fields=["transcript_anchor_term_label", "max_semester_gap", "updated_by", "updated_at"]
    )
    messages.success(request, "Transcript import rules saved.")
    return redirect("advising_list")


@login_required
def advising_cohort_overview(request):
    _guard_action_viewer(request.user)
    all_students = list(
        students_for_user(request.user).select_related(
            "latest_transcript_artifact",
            "latest_import_batch",
        ).order_by("student_name", "student_id")
    )
    for student in all_students:
        _decorate_student(student)
        _decorate_evaluation(student)
        decorate_student_dashboard(student)

    active_policy_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
    needs_review_count = (
        RuleValue.objects.filter(policy_version=active_policy_version, needs_review=True).count()
        if active_policy_version
        else 0
    )

    summary = build_dashboard_summary(all_students)
    advisors_count = len({student.advisor_id for student in all_students if student.advisor_id})
    return render(
        request,
        "advising/cohort_overview.html",
        {
            "dashboard_summary": summary,
            "all_students_count": len(all_students),
            "advisors_count": advisors_count,
            "active_policy_version": active_policy_version,
            "policy_needs_review_count": needs_review_count,
            "can_manage_policy": user_may_manage_advising_policy(request.user),
        },
    )


@login_required
@require_POST
def advising_profile_analyze(request, pk):
    _guard(request.user)
    student = get_object_or_404(
        students_for_user(request.user).select_related("latest_transcript_artifact"),
        pk=pk,
    )
    if (student.analysis_status or "").strip() in {"", "QUEUED", "PENDING", "ERROR", "STALE"}:
        enqueue_profile_analysis_tasks([student.pk], requested_by=request.user)
    return JsonResponse({"queued": True, "analysis_status": student.analysis_status})


@login_required
@require_POST
def advising_profile_delete(request, pk):
    _guard(request.user)
    student = get_object_or_404(students_for_user(request.user), pk=pk)
    label = student.student_id
    from .ai_cancel import mark_profile_ai_cancelled, revoke_advising_profile_celery_task

    mark_profile_ai_cancelled(student.pk)
    revoke_advising_profile_celery_task((student.analysis_celery_task_id or "").strip() or None)
    student.delete()
    messages.success(request, f"Removed advisee profile {label}.")
    return redirect("advising_list")


@login_required
@require_POST
def advising_profiles_delete_all(request):
    _guard(request.user)
    qs = personal_students_for_user(request.user)
    n = qs.count()
    if n:
        from .ai_cancel import mark_many_profiles_ai_cancelled, revoke_advising_profile_celery_task

        mark_many_profiles_ai_cancelled(list(qs.values_list("pk", flat=True)))
        for tid in qs.exclude(analysis_celery_task_id="").values_list("analysis_celery_task_id", flat=True):
            revoke_advising_profile_celery_task((tid or "").strip() or None)
        qs.delete()
    messages.success(request, f"Removed {n} advisee profile(s).")
    return redirect("advising_list")


@login_required
@require_GET
def advising_profiles_status(request):
    _guard(request.user)
    ids_param = (request.GET.get("ids") or "").strip()
    qs = students_for_user(request.user).select_related(
        "latest_transcript_artifact",
        "latest_import_batch",
    ).order_by("student_name", "student_id")
    if ids_param:
        try:
            ids = [int(item) for item in ids_param.split(",") if item.strip()]
        except ValueError:
            ids = []
        qs = qs.filter(pk__in=ids)
    profiles = list(qs)
    return JsonResponse({"profiles": [_student_status_payload(student) for student in profiles]})


@login_required
def advising_workspace(request, pk):
    _guard(request.user)
    student = get_object_or_404(
        students_for_user(request.user).select_related(
            "latest_transcript_artifact",
            "latest_import_batch",
        ),
        pk=pk,
    )
    simulation_form = AdvisingSimulationForm(prefix="simulate")
    note_form = AdvisingAdvisorNoteForm(prefix="note")
    action_form = AdvisingActionForm(prefix="action", student=student, user=request.user)

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "rerun_evaluation":
            workspace = get_student_workspace(student=student, force_rerun=True)
            mark_student_ai_outputs_stale(student=student)
            messages.success(request, "Deterministic advising evaluation has been re-run.")
            workspace["note_form"] = note_form
            workspace["simulation_form"] = simulation_form
            workspace["action_form"] = action_form
            workspace["notes"] = list(student.advisor_notes.select_related("author").all())
            workspace["student_actions"] = list(get_student_actions(student=student))
            workspace["note_entries"] = [
                {
                    "note": note,
                    "form": AdvisingAdvisorNoteForm(instance=note, prefix=f"edit-note-{note.pk}"),
                }
                for note in workspace["notes"]
            ]
            workspace["action_entries"] = [
                {
                    "action": item,
                    "status_form": AdvisingActionStatusForm(prefix=f"action-status-{item.pk}", initial={"status": item.status}),
                    "attachment_form": AdvisingActionAttachmentForm(prefix=f"action-attachment-{item.pk}"),
                }
                for item in workspace["student_actions"]
            ]
            workspace.update(build_cgpa_calculator_context(student, post=request.POST))
            workspace.update(official_forms_workspace_context(student=student))
            return render(request, "advising/workspace.html", workspace)
        if action == "simulate":
            simulation_form = AdvisingSimulationForm(request.POST, prefix="simulate")
        elif action == "create_action":
            action_form = AdvisingActionForm(request.POST, prefix="action", student=student, user=request.user)
            if action_form.is_valid():
                created_action = create_or_update_action(
                    student=student,
                    actor=request.user,
                    cleaned_data=action_form.cleaned_data,
                )
                change_action_status(action=created_action, actor=request.user, status=created_action.status, note="Action created.")
                messages.success(request, f"{created_action.get_action_type_display()} created.")
                return redirect("advising_workspace", pk=student.pk)
        elif action == "add_note":
            note_form = AdvisingAdvisorNoteForm(request.POST, prefix="note")
            if note_form.is_valid():
                note = note_form.save(commit=False)
                note.student = student
                note.author = request.user
                note.save()
                messages.success(request, "Advisor note added.")
                return redirect("advising_workspace", pk=student.pk)
        elif action == "edit_note":
            note = get_object_or_404(AdvisingAdvisorNote, pk=request.POST.get("note_id"), student=student, author=request.user)
            edit_form = AdvisingAdvisorNoteForm(request.POST, instance=note, prefix=f"edit-note-{note.pk}")
            if edit_form.is_valid():
                edit_form.save()
                messages.success(request, "Advisor note updated.")
                return redirect("advising_workspace", pk=student.pk)
        elif action == "delete_note":
            note = get_object_or_404(AdvisingAdvisorNote, pk=request.POST.get("note_id"), student=student, author=request.user)
            note.delete()
            messages.success(request, "Advisor note deleted.")
            return redirect("advising_workspace", pk=student.pk)
        elif action == "toggle_pin_note":
            note = get_object_or_404(AdvisingAdvisorNote, pk=request.POST.get("note_id"), student=student, author=request.user)
            note.pinned = not note.pinned
            note.save(update_fields=["pinned", "updated_at"])
            messages.success(request, "Advisor note updated.")
            return redirect("advising_workspace", pk=student.pk)
        elif action == "update_action_status":
            advising_action = get_object_or_404(AdvisingAction, pk=request.POST.get("action_id"), student=student)
            status_form = AdvisingActionStatusForm(request.POST, prefix=f"action-status-{advising_action.pk}")
            if status_form.is_valid():
                change_action_status(
                    action=advising_action,
                    actor=request.user,
                    status=status_form.cleaned_data["status"],
                    note=status_form.cleaned_data["status_note"],
                )
                messages.success(request, "Action status updated.")
                return redirect("advising_workspace", pk=student.pk)
        elif action == "generate_action_document":
            advising_action = get_object_or_404(AdvisingAction, pk=request.POST.get("action_id"), student=student)
            generate_action_record_document(action=advising_action, actor=request.user)
            messages.success(request, "Action record generated.")
            return redirect("advising_workspace", pk=student.pk)
        elif action == "upload_action_attachment":
            advising_action = get_object_or_404(AdvisingAction, pk=request.POST.get("action_id"), student=student)
            attachment_form = AdvisingActionAttachmentForm(request.POST, request.FILES, prefix=f"action-attachment-{advising_action.pk}")
            if attachment_form.is_valid():
                attach_uploaded_file(
                    action=advising_action,
                    actor=request.user,
                    uploaded_file=attachment_form.cleaned_data["file"],
                    label=attachment_form.cleaned_data["label"],
                )
                messages.success(request, "Attachment uploaded.")
                return redirect("advising_workspace", pk=student.pk)

    workspace = get_student_workspace(student=student, simulation_form=simulation_form if request.method == "POST" and request.POST.get("action") == "simulate" else None)
    notes = list(student.advisor_notes.select_related("author").all())
    student_actions = list(get_student_actions(student=student))
    workspace["notes"] = notes
    workspace["note_form"] = note_form
    workspace["simulation_form"] = simulation_form
    workspace["action_form"] = action_form
    workspace["student_actions"] = student_actions
    workspace["note_entries"] = [
        {
            "note": note,
            "form": AdvisingAdvisorNoteForm(instance=note, prefix=f"edit-note-{note.pk}"),
        }
        for note in notes
    ]
    workspace["action_entries"] = [
        {
            "action": item,
            "status_form": AdvisingActionStatusForm(prefix=f"action-status-{item.pk}", initial={"status": item.status}),
            "attachment_form": AdvisingActionAttachmentForm(prefix=f"action-attachment-{item.pk}"),
        }
        for item in student_actions
    ]
    workspace.update(build_cgpa_calculator_context(student, post=request.POST if request.method == "POST" else None))
    workspace.update(official_forms_workspace_context(student=student))
    return render(
        request,
        "advising/workspace.html",
        workspace,
    )


@login_required
def advising_actions_dashboard(request):
    _guard_action_viewer(request.user)
    actions_qs = actions_for_user(request.user).select_related("student", "owner", "created_by", "assigned_to")
    filters = {
        "status": request.GET.get("status", "").strip(),
        "action_type": request.GET.get("action_type", "").strip(),
        "student_q": request.GET.get("student_q", "").strip(),
    }
    if filters["status"]:
        actions_qs = actions_qs.filter(status=filters["status"])
    if filters["action_type"]:
        actions_qs = actions_qs.filter(action_type=filters["action_type"])
    if filters["student_q"]:
        actions_qs = actions_qs.filter(student__student_name__icontains=filters["student_q"]) | actions_qs.filter(student__student_id__icontains=filters["student_q"])
    actions = list(actions_qs.prefetch_related("linked_courses__course").order_by("-updated_at"))
    return render(
        request,
        "advising/actions_dashboard.html",
        {
            "actions": actions,
            "filters": filters,
            "status_choices": AdvisingAction.STATUS_CHOICES,
            "type_choices": AdvisingAction.TYPE_CHOICES,
        },
    )


@login_required
def advising_action_detail(request, action_id):
    _guard_action_viewer(request.user)
    action_obj = get_object_or_404(
        actions_for_user(request.user).select_related(
            "student",
            "owner",
            "created_by",
            "assigned_to",
            "latest_status_changed_by",
            "latest_evaluation_run",
        ).prefetch_related(
            "linked_courses__course",
            "attachments__artifact",
            "generated_documents__artifact",
            "status_logs__changed_by",
            "audit_logs__actor",
        ),
        pk=action_id,
    )

    status_form = AdvisingActionStatusForm(prefix=f"action-status-{action_obj.pk}", initial={"status": action_obj.status})
    attachment_form = AdvisingActionAttachmentForm(prefix=f"action-attachment-{action_obj.pk}")
    edit_form = AdvisingActionForm(instance=action_obj, prefix="edit-action", student=action_obj.student, user=request.user)
    ai_draft = action_obj.ai_outputs.filter(output_type="ACTION_DRAFT").order_by("-generated_at", "-id").first()
    can_edit_action = can_manage_action(request.user, action_obj) and not action_obj.is_payload_frozen
    is_official = is_official_form_action(action_obj)
    official_form_key = form_key_for_action(action_obj) if is_official else None
    official_form_docx_eligible = is_official and is_advisory_form_docx_eligible(action_obj)
    official_form_docx_exists = (
        get_existing_official_form_docx(action_obj) is not None if official_form_docx_eligible else False
    )
    public_sign_link_eligible = is_official and can_create_public_sign_link(user=request.user, action=action_obj)
    active_public_sign_token = get_active_public_sign_token(action_obj) if is_official else None
    public_sign_url = request.session.pop(f"advising_public_sign_url_{action_obj.pk}", None)
    official_form_final_docx_eligible = is_official and is_final_advisory_form_docx_eligible(action_obj)
    official_form_final_docx_exists = (
        get_existing_final_official_form_docx(action_obj) is not None if official_form_final_docx_eligible else False
    )

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "edit_action":
            if is_official:
                raise PermissionDenied("Use the official form page to edit this action.")
            if not can_manage_action(request.user, action_obj):
                raise PermissionDenied("You do not have permission to edit this advising action.")
            edit_form = AdvisingActionForm(request.POST, instance=action_obj, prefix="edit-action", student=action_obj.student, user=request.user)
            if edit_form.is_valid():
                create_or_update_action(student=action_obj.student, actor=request.user, cleaned_data=edit_form.cleaned_data, action=action_obj)
                messages.success(request, "Advising action updated.")
                return redirect("advising_action_detail", action_id=action_obj.pk)
        elif action == "update_action_status":
            if not can_manage_action(request.user, action_obj):
                raise PermissionDenied("You do not have permission to change this action status.")
            status_form = AdvisingActionStatusForm(request.POST, prefix=f"action-status-{action_obj.pk}")
            if status_form.is_valid():
                change_action_status(action=action_obj, actor=request.user, status=status_form.cleaned_data["status"], note=status_form.cleaned_data["status_note"])
                messages.success(request, "Action status updated.")
                return redirect("advising_action_detail", action_id=action_obj.pk)
        elif action == "generate_action_document":
            if not can_manage_action(request.user, action_obj):
                raise PermissionDenied("You do not have permission to generate action documents.")
            generate_action_record_document(action=action_obj, actor=request.user)
            messages.success(request, "Action record generated.")
            return redirect("advising_action_detail", action_id=action_obj.pk)
        elif action == "upload_action_attachment":
            if not can_manage_action(request.user, action_obj):
                raise PermissionDenied("You do not have permission to attach files to this action.")
            attachment_form = AdvisingActionAttachmentForm(request.POST, request.FILES, prefix=f"action-attachment-{action_obj.pk}")
            if attachment_form.is_valid():
                attach_uploaded_file(action=action_obj, actor=request.user, uploaded_file=attachment_form.cleaned_data["file"], label=attachment_form.cleaned_data["label"])
                messages.success(request, "Attachment uploaded.")
                return redirect("advising_action_detail", action_id=action_obj.pk)
        elif action == "generate_ai_draft":
            if not can_manage_action(request.user, action_obj):
                raise PermissionDenied("You do not have permission to refresh AI drafts for this action.")
            ai_draft = generate_action_draft(action=action_obj, force=True)
            messages.success(request, "AI drafting assistance refreshed.")
            return redirect("advising_action_detail", action_id=action_obj.pk)

    return render(
        request,
        "advising/action_detail.html",
        {
            "action_obj": action_obj,
            "status_form": status_form,
            "attachment_form": attachment_form,
            "edit_form": edit_form,
            "ai_draft": ai_draft,
            "can_edit_action": can_edit_action,
            "is_official_form": is_official,
            "official_form_key": official_form_key,
            "official_form_docx_eligible": official_form_docx_eligible,
            "official_form_docx_exists": official_form_docx_exists,
            "public_sign_link_eligible": public_sign_link_eligible,
            "active_public_sign_token": active_public_sign_token,
            "public_sign_url": public_sign_url,
            "official_form_final_docx_eligible": official_form_final_docx_eligible,
            "official_form_final_docx_exists": official_form_final_docx_exists,
        },
    )


@login_required
def advising_projection_dashboard(request, run_id=None):
    _guard(request.user)
    run = get_projection_run_for_advisor(user=request.user, run_id=run_id)
    dash_engine = projection_dashboard_engine_context(request.user)
    projection_context = current_projection_context_for_user(request.user)
    submission_ctx = projection_submission_context(user=request.user, run=run)
    show_aggregation = request.GET.get("show_aggregation") == "1"

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "generate_run":
            target_term = projection_context["target_term_code"]
            run = generate_projection_run(advisor=request.user, target_term=target_term)
            messages.success(
                request,
                f"Draft projections for {run.student_projections.count()} advisees are ready (run #{run.pk}, "
                "Projection Engine v2). Open the review report for this run below.",
            )
            return redirect("advising_projection_dashboard_run", run_id=run.pk)
        elif run is not None and action == "submit_projection_run":
            try:
                submission = submit_projection_run_to_active_request(user=request.user, run=run)
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, f"Projection run #{run.pk} submitted for request “{submission.request.title}”.")
            return redirect("advising_projection_dashboard_run", run_id=run.pk)
        elif run is not None and action in {
            "export_detailed",
            "export_aggregated",
            "export_matrix",
            "export_registrar_demand",
        }:
            if action == "export_detailed":
                return export_projection_run_detailed_xlsx(run)
            if action == "export_aggregated":
                return export_projection_run_aggregated_xlsx(run)
            if action == "export_matrix":
                return export_projection_run_matrix_xlsx(run)
            if action == "export_registrar_demand":
                return export_projection_run_registrar_aggregate_xlsx(run)

    summary = run_dashboard_summary(run)
    aggregation = []
    if run is not None and show_aggregation:
        aggregation = aggregate_projection_run(run)

    return render(
        request,
        "advising/projections.html",
        {
            **dash_engine,
            "can_manage_projection_engine_settings": user_may_manage_advising_policy(request.user),
            "can_create_projection_requests": user_effective_role_in(request.user, "REGISTRAR"),
            "current_run": run,
            "summary": summary,
            "aggregation": aggregation,
            "show_aggregation": show_aggregation,
            "projection_context": projection_context,
            **submission_ctx,
        },
    )


@login_required
def advising_projection_student_detail(request, run_id: int, projection_id: int):
    """Per-student projection drill-down (review, overrides, commentary) — kept off the hub page for performance."""
    _guard(request.user)
    run = get_object_or_404(
        projection_runs_for_user(request.user).select_related("policy_version", "settings"),
        pk=run_id,
    )
    if not (request.method == "POST" and request.POST.get("action") == "override_projection"):
        mark_projection_staleness(run)
    can_edit_projection_run = not (run.advisor_id == request.user.id and run_is_accepted_submission(run))
    projection = get_object_or_404(
        StudentProjection.objects.select_related("student", "run", "curriculum_plan", "evaluation_run").prefetch_related(
            "items__course",
            "exclusions",
            "override_logs__course",
            "ai_outputs",
        ),
        pk=projection_id,
        run=run,
    )

    bound_override_form = None
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "review_projection":
            review_form = ProjectionReviewForm(request.POST, prefix=f"review-{projection.pk}")
            if review_form.is_valid():
                update_projection_review_status(
                    projection=projection,
                    actor=request.user,
                    status=review_form.cleaned_data["status"],
                )
                messages.success(request, f"Updated projection status for {projection.student.student_id}.")
                return redirect("advising_projection_student_detail", run_id=run.pk, projection_id=projection.pk)
        elif action == "override_projection":
            if not can_edit_projection_run:
                messages.error(request, "Accepted submitted projection runs are read-only. Generate a new draft run for further changes.")
                return redirect("advising_projection_student_detail", run_id=run.pk, projection_id=projection.pk)
            override_form = ProjectionOverrideForm(request.POST, prefix=f"override-{projection.pk}")
            if override_form.is_valid():
                try:
                    apply_projection_override(
                        projection=projection,
                        actor=request.user,
                        course=override_form.cleaned_data["course"],
                        action=override_form.cleaned_data["action"],
                        override_reason=override_form.cleaned_data["override_reason"],
                    )
                except ValueError as exc:
                    override_form.add_error("course", str(exc))
                    bound_override_form = override_form
                else:
                    messages.success(request, f"Updated projection override for {projection.student.student_id}.")
                    return redirect("advising_projection_student_detail", run_id=run.pk, projection_id=projection.pk)
        elif action == "generate_projection_commentary":
            generate_projection_commentary(projection=projection, force=True)
            messages.success(request, f"AI projection commentary refreshed for {projection.student.student_id}.")
            return redirect("advising_projection_student_detail", run_id=run.pk, projection_id=projection.pk)

    student = projection.student
    _decorate_student(student)
    _decorate_evaluation(student)
    decorate_student_dashboard(student)
    projection.display_student = student
    projection.review_form = ProjectionReviewForm(
        prefix=f"review-{projection.pk}",
        initial={"status": projection.status},
    )
    projection.override_form = bound_override_form or ProjectionOverrideForm(prefix=f"override-{projection.pk}")
    projection = enrich_projection_for_display(projection)
    projection.ai_commentary = projection.ai_outputs.filter(output_type="PROJECTION_COMMENTARY").order_by("-generated_at", "-id").first()

    return render(
        request,
        "advising/projection_student_detail.html",
        {
            "run": run,
            "projection": projection,
            "current_registrations": merged_current_registration_rows_for_profile(student),
            "can_edit_projection_run": can_edit_projection_run,
        },
    )


@login_required
def advising_registrar_projection_hub(request):
    _guard_policy_manager(request.user)
    registrar_scope = projection_request_scope_for_user(request.user)
    projection_context = current_projection_context_for_user(request.user)
    request_form = RegistrarProjectionRequestForm()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create_projection_request":
            request_form = RegistrarProjectionRequestForm(request.POST)
            if request_form.is_valid():
                projection_request = request_form.save(commit=False)
                target_label = projection_context["target_term_label"]
                target_year = target_label.split(" ", 1)[0] if target_label else ""
                scope_label = registrar_scope["target_unit"] or registrar_scope["target_department"]
                projection_request.title = f"{target_label} Projections" + (f" — {scope_label}" if scope_label else "")
                projection_request.target_academic_year = target_year
                projection_request.target_term_label = projection_context["target_term_code"]
                projection_request.status = RegistrarProjectionRequest.STATUS_OPEN
                projection_request.created_by = request.user
                projection_request.scope_level = registrar_scope["scope_level"]
                projection_request.target_department = registrar_scope["target_department"]
                projection_request.target_unit = registrar_scope["target_unit"]
                projection_request.save()
                messages.success(request, f"Projection request “{projection_request.title}” created.")
                return redirect("advising_registrar_projection_hub")
        elif action == "close_projection_request":
            projection_request = get_object_or_404(registrar_projection_requests_for_user(request.user), pk=request.POST.get("request_id"))
            if projection_request.status == RegistrarProjectionRequest.STATUS_OPEN:
                projection_request.status = RegistrarProjectionRequest.STATUS_CLOSED
                projection_request.save(update_fields=["status", "updated_at"])
                messages.success(request, f"Projection request “{projection_request.title}” closed.")
            else:
                messages.info(request, "Only open projection requests can be closed.")
            return redirect("advising_registrar_projection_hub")

    projection_requests = list(registrar_projection_requests_for_user(request.user).select_related("created_by").prefetch_related("submissions")[:80])
    request_summary_rows = projection_request_summary_rows(projection_requests)
    runs = list(
        projection_runs_for_user(request.user).select_related("advisor", "policy_version", "settings").order_by("-generated_at")[:60]
    )
    submissions = list(registrar_projection_submissions_for_user(request.user)[:80])
    return render(
        request,
        "advising/registrar_projections.html",
        {
            "runs": runs,
            "request_form": request_form,
            "projection_requests": projection_requests,
            "request_summary_rows": request_summary_rows,
            "submissions": submissions,
            "registrar_scope": registrar_scope,
            "projection_context": projection_context,
            "can_run_advisory_audit": user_may_run_advisory_audit(request.user),
        },
    )


def _projection_run_review_filter_params(request):
    if request.method == "POST":
        raw = (request.POST.get("review_filters") or "").strip()
        pairs = dict(parse_qsl(raw, keep_blank_values=True))
        level = (pairs.get("level") or "").strip()
        status_f = (pairs.get("status") or "").strip()
        warnings_only = pairs.get("warnings", "") == "1"
    else:
        level = request.GET.get("level", "").strip()
        status_f = request.GET.get("status", "").strip()
        warnings_only = request.GET.get("warnings") == "1"
    return level, status_f, warnings_only


def _projection_run_review_filter_query_string(level: str, status_f: str, warnings_only: bool) -> str:
    q: dict[str, str] = {}
    if level:
        q["level"] = level
    if status_f:
        q["status"] = status_f
    if warnings_only:
        q["warnings"] = "1"
    return urlencode(q)


def _projection_run_review_open_student(request) -> str:
    return (request.GET.get("open_student") or request.POST.get("open_student") or "").strip()


@login_required
def advising_projection_run_review(request, run_id: int):
    _guard(request.user)
    run = get_object_or_404(
        projection_runs_for_user(request.user).select_related("advisor", "policy_version", "settings"),
        pk=run_id,
    )
    lightweight_edit_post = request.method == "POST" and request.POST.get("action") in {
        "add_next_semester_course",
        "remove_next_semester_course",
    }
    if not lightweight_edit_post:
        mark_projection_staleness(run)
        run.refresh_from_db()
    can_edit_projection_run = not (run.advisor_id == request.user.id and run_is_accepted_submission(run))

    def _render_review(
        *,
        invalid_add_forms=None,
        open_target_student_id: str = "",
        force_include_student_id: str = "",
    ):
        level, status_f, warnings_only = _projection_run_review_filter_params(request)
        projections = load_run_review_projections(run)
        presentation = build_projection_matrix_presentation(
            run=run,
            projections=projections,
            level_filter=level,
            status_filter=status_f,
            warnings_only=warnings_only,
        )
        student_cards = build_projection_run_student_cards(
            run=run,
            projections=projections,
            level_filter=level,
            status_filter=status_f,
            warnings_only=warnings_only,
            invalid_add_forms=invalid_add_forms or {},
            open_target_student_id=open_target_student_id,
            force_include_student_id=force_include_student_id,
        )
        review_filter_query = _projection_run_review_filter_query_string(level, status_f, warnings_only)
        status_choices = [
            ("", "All statuses"),
            ("READY", "READY"),
            ("READY_WITH_WARNINGS", "READY_WITH_WARNINGS"),
            ("LIMITED", "LIMITED"),
            ("BLOCKED", "BLOCKED"),
            ("PENDING_DATA", "PENDING_DATA"),
        ]
        latest_own = latest_projection_run_for_advisor(run.advisor)
        newer_projection_run = latest_own if latest_own and latest_own.pk != run.pk else None
        return render(
            request,
            "advising/projection_run_review.html",
            {
                "run": run,
                "presentation": presentation,
                "student_cards": student_cards,
                "filter_level": level,
                "filter_status": status_f,
                "filter_warnings_only": warnings_only,
                "status_choices": status_choices,
                "review_filter_query": review_filter_query,
                "student_cards_total": presentation.get("student_cards_total", 0),
                "student_cards_filtered": presentation.get("student_cards_filtered", 0),
                "can_edit_projection_run": can_edit_projection_run,
                "newer_projection_run": newer_projection_run,
                "projection_engine_label": (run.generation_summary_json or {}).get("projection_engine_label")
                or "Projection Engine v2",
                **projection_submission_context(user=request.user, run=run),
            },
        )

    if request.method == "POST":
        action = request.POST.get("action")
        level, status_f, warnings_only = _projection_run_review_filter_params(request)
        fq = _projection_run_review_filter_query_string(level, status_f, warnings_only)
        if action == "add_next_semester_course":
            if not can_edit_projection_run:
                messages.error(request, "Accepted submitted projection runs are read-only. Generate a new draft run for further changes.")
                return _render_review(open_target_student_id=_projection_run_review_open_student(request))
            try:
                proj_id = int(request.POST.get("projection_id", 0) or 0)
            except ValueError:
                proj_id = 0
            proj = get_object_or_404(StudentProjection, pk=proj_id, run=run)
            prefix = f"p{proj.pk}"
            form = ProjectionManualCoursePickForm(
                request.POST,
                prefix=prefix,
                projection=proj,
                student=proj.student,
                curriculum_plan=proj.curriculum_plan,
            )
            if form.is_valid():
                try:
                    apply_projection_override(
                        projection=proj,
                        actor=request.user,
                        course=form.cleaned_data["course"],
                        action="add",
                        override_reason=(form.cleaned_data.get("override_reason") or "").strip(),
                    )
                except ValueError as exc:
                    form.add_error("course", str(exc))
                    sid = (proj.student.student_id or "").strip()
                    return _render_review(
                        invalid_add_forms={proj.pk: form},
                        open_target_student_id=sid,
                        force_include_student_id=sid,
                    )
                messages.success(request, f"Added {form.cleaned_data['course'].code} to next-semester projection.")
                q = dict(parse_qsl(fq, keep_blank_values=True)) if fq else {}
                q["open_student"] = (proj.student.student_id or "").strip()
                return redirect(f"{reverse('advising_projection_run_review', args=[run.pk])}?{urlencode(q)}")
            sid = (proj.student.student_id or "").strip()
            return _render_review(
                invalid_add_forms={proj.pk: form},
                open_target_student_id=sid,
                force_include_student_id=sid,
            )
        if action == "remove_next_semester_course":
            if not can_edit_projection_run:
                messages.error(request, "Accepted submitted projection runs are read-only. Generate a new draft run for further changes.")
                return _render_review(open_target_student_id=_projection_run_review_open_student(request))
            try:
                proj_id = int(request.POST.get("projection_id", 0) or 0)
            except ValueError:
                proj_id = 0
            proj = get_object_or_404(StudentProjection, pk=proj_id, run=run)
            try:
                course = Course.objects.get(pk=int(request.POST.get("course_id", 0)), active=True)
            except (ValueError, Course.DoesNotExist):
                messages.error(request, "Invalid course.")
                return _render_review(open_target_student_id=_projection_run_review_open_student(request))
            apply_projection_override(
                projection=proj,
                actor=request.user,
                course=course,
                action="remove",
                override_reason=(request.POST.get("override_reason") or "").strip(),
            )
            messages.success(
                request,
                f"Removed {course.code} from the visible next-semester list. Original engine output remains on file.",
            )
            q = dict(parse_qsl(fq, keep_blank_values=True)) if fq else {}
            q["open_student"] = (proj.student.student_id or "").strip()
            return redirect(f"{reverse('advising_projection_run_review', args=[run.pk])}?{urlencode(q)}")
        if action == "submit_projection_run":
            try:
                submission = submit_projection_run_to_active_request(user=request.user, run=run)
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, f"Projection run #{run.pk} submitted for request “{submission.request.title}”.")
            return redirect("advising_projection_run_review", run_id=run.pk)

    open_sid = _projection_run_review_open_student(request)
    return _render_review(open_target_student_id=open_sid)


@login_required
def advising_projection_submission_review(request, submission_id: int):
    _guard_policy_manager(request.user)
    submission = get_object_or_404(
        ProjectionRunSubmission.objects.select_related("request", "advisor", "projection_run", "projection_run__policy_version"),
        pk=submission_id,
    )
    if not registrar_projection_submissions_for_user(request.user).filter(pk=submission.pk).exists():
        raise PermissionDenied("This projection submission is outside your registrar scope.")
    run = submission.projection_run
    mark_projection_staleness(run)
    run.refresh_from_db()
    can_edit_projection_run = submission.status != ProjectionRunSubmission.STATUS_ACCEPTED

    def _render_review(
        *,
        invalid_add_forms=None,
        open_target_student_id: str = "",
        force_include_student_id: str = "",
    ):
        level, status_f, warnings_only = _projection_run_review_filter_params(request)
        projections = load_run_review_projections(run)
        presentation = build_projection_matrix_presentation(
            run=run,
            projections=projections,
            level_filter=level,
            status_filter=status_f,
            warnings_only=warnings_only,
        )
        student_cards = build_projection_run_student_cards(
            run=run,
            projections=projections,
            level_filter=level,
            status_filter=status_f,
            warnings_only=warnings_only,
            invalid_add_forms=invalid_add_forms or {},
            open_target_student_id=open_target_student_id,
            force_include_student_id=force_include_student_id,
        )
        review_filter_query = _projection_run_review_filter_query_string(level, status_f, warnings_only)
        status_choices = [
            ("", "All statuses"),
            ("READY", "READY"),
            ("READY_WITH_WARNINGS", "READY_WITH_WARNINGS"),
            ("LIMITED", "LIMITED"),
            ("BLOCKED", "BLOCKED"),
            ("PENDING_DATA", "PENDING_DATA"),
        ]
        latest_own = latest_projection_run_for_advisor(run.advisor)
        newer_projection_run = latest_own if latest_own and latest_own.pk != run.pk else None
        return render(
            request,
            "advising/projection_run_review.html",
            {
                "run": run,
                "presentation": presentation,
                "student_cards": student_cards,
                "filter_level": level,
                "filter_status": status_f,
                "filter_warnings_only": warnings_only,
                "status_choices": status_choices,
                "review_filter_query": review_filter_query,
                "student_cards_total": presentation.get("student_cards_total", 0),
                "student_cards_filtered": presentation.get("student_cards_filtered", 0),
                "registrar_review_mode": True,
                "submission": submission,
                "active_projection_request": submission.request,
                "projection_submission": submission,
                "can_edit_projection_run": can_edit_projection_run,
                "can_submit_projection": False,
                "projection_submit_block_reason": "",
                "newer_projection_run": newer_projection_run,
                "projection_engine_label": (run.generation_summary_json or {}).get("projection_engine_label")
                or "Projection Engine v2",
            },
        )

    if request.method == "POST":
        action = request.POST.get("action")
        level, status_f, warnings_only = _projection_run_review_filter_params(request)
        fq = _projection_run_review_filter_query_string(level, status_f, warnings_only)
        if action == "return_submission":
            try:
                return_projection_submission(
                    submission=submission,
                    actor=request.user,
                    note=(request.POST.get("return_note") or "").strip(),
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Projection submission returned to advisor.")
            return redirect("advising_projection_submission_review", submission_id=submission.pk)
        if action == "accept_submission":
            accept_projection_submission(submission=submission, actor=request.user)
            messages.success(request, "Projection submission accepted.")
            return redirect("advising_projection_submission_review", submission_id=submission.pk)
        if action == "add_next_semester_course":
            if not can_edit_projection_run:
                messages.error(request, "Accepted submissions are read-only.")
                return _render_review(open_target_student_id=_projection_run_review_open_student(request))
            try:
                proj_id = int(request.POST.get("projection_id", 0) or 0)
            except ValueError:
                proj_id = 0
            proj = get_object_or_404(StudentProjection, pk=proj_id, run=run)
            prefix = f"p{proj.pk}"
            form = ProjectionManualCoursePickForm(
                request.POST,
                prefix=prefix,
                projection=proj,
                student=proj.student,
                curriculum_plan=proj.curriculum_plan,
            )
            if form.is_valid():
                try:
                    apply_projection_override(
                        projection=proj,
                        actor=request.user,
                        course=form.cleaned_data["course"],
                        action="add",
                        override_reason=(form.cleaned_data.get("override_reason") or "Registrar review adjustment").strip(),
                    )
                except ValueError as exc:
                    form.add_error("course", str(exc))
                    sid = (proj.student.student_id or "").strip()
                    return _render_review(invalid_add_forms={proj.pk: form}, open_target_student_id=sid, force_include_student_id=sid)
                refresh_submission_snapshot(submission=submission, actor=request.user, action="registrar_edit")
                messages.success(request, f"Added {form.cleaned_data['course'].code} to submitted projection.")
                q = dict(parse_qsl(fq, keep_blank_values=True)) if fq else {}
                q["open_student"] = (proj.student.student_id or "").strip()
                return redirect(f"{reverse('advising_projection_submission_review', args=[submission.pk])}?{urlencode(q)}")
            sid = (proj.student.student_id or "").strip()
            return _render_review(invalid_add_forms={proj.pk: form}, open_target_student_id=sid, force_include_student_id=sid)
        if action == "remove_next_semester_course":
            if not can_edit_projection_run:
                messages.error(request, "Accepted submissions are read-only.")
                return _render_review(open_target_student_id=_projection_run_review_open_student(request))
            try:
                proj_id = int(request.POST.get("projection_id", 0) or 0)
            except ValueError:
                proj_id = 0
            proj = get_object_or_404(StudentProjection, pk=proj_id, run=run)
            try:
                course = Course.objects.get(pk=int(request.POST.get("course_id", 0)), active=True)
            except (ValueError, Course.DoesNotExist):
                messages.error(request, "Invalid course.")
                return _render_review(open_target_student_id=_projection_run_review_open_student(request))
            apply_projection_override(
                projection=proj,
                actor=request.user,
                course=course,
                action="remove",
                override_reason=(request.POST.get("override_reason") or "Registrar review adjustment").strip(),
            )
            refresh_submission_snapshot(submission=submission, actor=request.user, action="registrar_edit")
            messages.success(request, f"Removed {course.code} from submitted projection.")
            q = dict(parse_qsl(fq, keep_blank_values=True)) if fq else {}
            q["open_student"] = (proj.student.student_id or "").strip()
            return redirect(f"{reverse('advising_projection_submission_review', args=[submission.pk])}?{urlencode(q)}")

    open_sid = _projection_run_review_open_student(request)
    return _render_review(open_target_student_id=open_sid)


@login_required
def advising_projection_run_registrar_demand(request, run_id: int):
    _guard(request.user)
    run = get_object_or_404(
        projection_runs_for_user(request.user).select_related("advisor", "policy_version"),
        pk=run_id,
    )
    mark_projection_staleness(run)
    run.refresh_from_db()
    presentation = build_projection_matrix_presentation(run=run)
    demand_rows = build_registrar_demand_rows(run)
    return render(
        request,
        "advising/projection_run_registrar_demand.html",
        {
            "run": run,
            "run_header": presentation["run_header"],
            "demand_rows": demand_rows,
        },
    )


@login_required
def advising_projection_run_pdf_matrix(request, run_id: int):
    _guard(request.user)
    run = get_object_or_404(projection_runs_for_user(request.user).select_related("advisor", "policy_version"), pk=run_id)
    level = request.GET.get("level", "").strip()
    status_f = request.GET.get("status", "").strip()
    warnings_only = request.GET.get("warnings") == "1"
    presentation = build_projection_matrix_presentation(
        run=run,
        projections=load_run_review_projections(run),
        level_filter=level,
        status_filter=status_f,
        warnings_only=warnings_only,
    )
    body = build_advisor_matrix_pdf_bytes(presentation=presentation)
    response = HttpResponse(body, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="projection_run_{run.pk}_matrix.pdf"'
    return response


@login_required
def advising_projection_run_pdf_registrar(request, run_id: int):
    _guard(request.user)
    run = get_object_or_404(projection_runs_for_user(request.user).select_related("advisor", "policy_version"), pk=run_id)
    presentation = build_projection_matrix_presentation(run=run, projections=load_run_review_projections(run))
    demand_rows = build_registrar_demand_rows(run)
    body = build_registrar_demand_pdf_bytes(run_header=presentation["run_header"], demand_rows=demand_rows)
    response = HttpResponse(body, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="projection_run_{run.pk}_registrar_demand.pdf"'
    return response


@login_required
def advising_policy_overview(request):
    _guard_policy_manager(request.user)
    policy_pack = get_policy_pack(DEFAULT_POLICY_PACK_CODE)
    active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
    versions = list(policy_pack.versions.select_related("uploaded_by", "approved_by", "cloned_from").order_by("-version_number"))

    if request.method == "POST":
        action = request.POST.get("action")
        version = None
        version_id = request.POST.get("version_id")
        if version_id:
            version = get_object_or_404(PolicyPackVersion, pk=version_id, policy_pack=policy_pack)

        try:
            if action == "clone":
                source_version = version or active_version
                if not source_version:
                    raise ValueError("No policy version is available to clone yet.")
                form = PolicyCloneForm(request.POST)
                if form.is_valid():
                    cloned = clone_policy_version(source_version=source_version, actor=request.user, notes=form.cleaned_data["notes"])
                    messages.success(request, f"Created draft policy version v{cloned.version_number}.")
                    return redirect("advising_policy_overview")
            elif action == "publish" and version:
                form = PolicyPublishForm(request.POST)
                if form.is_valid():
                    publish_policy_version(version=version, actor=request.user, effective_from=form.cleaned_data["effective_from"])
                    messages.success(request, f"Published policy version v{version.version_number}.")
                    return redirect("advising_policy_overview")
            elif action == "archive" and version:
                archive_policy_version(version=version, actor=request.user)
                messages.success(request, f"Archived policy version v{version.version_number}.")
                return redirect("advising_policy_overview")
        except Exception as exc:
            messages.error(request, str(exc))

    group_summaries = get_group_counts(active_version) if active_version else []
    draft_versions = [version for version in versions if version.status == PolicyPackVersion.STATUS_DRAFT]
    archived_versions = [version for version in versions if version.status == PolicyPackVersion.STATUS_ARCHIVED]
    return render(
        request,
        "advising/policy_overview.html",
        {
            "policy_pack": policy_pack,
            "active_version": active_version,
            "draft_versions": draft_versions,
            "archived_versions": archived_versions,
            "group_summaries": group_summaries,
            "clone_form": PolicyCloneForm(),
            "publish_form": PolicyPublishForm(),
            "group_registry": RULE_GROUP_REGISTRY,
        },
    )


@login_required
def advising_rule_group_editor(request, version_id: int, group_code: str):
    _guard_policy_manager(request.user)
    policy_version = get_object_or_404(PolicyPackVersion.objects.select_related("policy_pack"), pk=version_id)
    bundle = get_rule_group_bundle(policy_version, group_code)

    if request.method == "POST":
        action = request.POST.get("action")
        value = None
        value_id = request.POST.get("value_id")
        if value_id:
            value = RuleValue.objects.filter(
                pk=value_id,
                policy_version=policy_version,
                rule_definition=bundle["definition"],
            ).first()

        if action == "delete":
            if not value:
                messages.warning(request, "That rule row no longer exists. The page has been refreshed.")
                return redirect("advising_policy_group", version_id=policy_version.pk, group_code=group_code)
            old_snapshot = serialize_rule_value(value)
            value.delete()
            log_policy_audit(
                action=RuleAuditLog.ACTION_DELETED,
                actor=request.user,
                policy_version=policy_version,
                entity_type="rule_value",
                entity_id=str(value_id),
                old_value=old_snapshot,
                new_value={},
                notes="Rule row deleted from registrar editor.",
            )
            messages.success(request, "Rule row deleted.")
            return redirect("advising_policy_group", version_id=policy_version.pk, group_code=group_code)

        prefix = f"row-{value.pk}" if value else (f"row-{value_id}" if value_id else "new")
        form = RuleValueForm(request.POST, group_code=group_code, prefix=prefix)
        if form.is_valid():
            if value_id and value is None:
                messages.info(
                    request,
                    "This rule row was refreshed while you were editing it, so your changes were saved as a new row.",
                )
            upsert_rule_value_from_cleaned_data(
                policy_version=policy_version,
                rule_definition=bundle["definition"],
                cleaned_data=form.cleaned_data,
                actor=request.user,
                instance=value,
            )
            messages.success(request, "Rule row saved.")
            return redirect("advising_policy_group", version_id=policy_version.pk, group_code=group_code)
        messages.error(request, "Please correct the highlighted rule values.")
    row_forms = [
        {"value": value, "form": RuleValueForm(initial=_rule_value_initial(group_code, value), group_code=group_code, prefix=f"row-{value.pk}")}
        for value in bundle["values"]
    ]
    new_form = RuleValueForm(group_code=group_code, prefix="new")
    return render(
        request,
        "advising/rule_group_editor.html",
        {
            "policy_version": policy_version,
            "bundle": bundle,
            "row_forms": row_forms,
            "new_form": new_form,
        },
    )


def _curriculum_plan_in_staff_scope(plan: CurriculumPlan, allowed_specs: list[str]) -> bool:
    return bool(allowed_specs) and plan.specialization in allowed_specs


@login_required
def advising_curriculum_management(request):
    _guard_policy_manager(request.user)
    staff_profile = StaffProfile.objects.filter(user=request.user).only("unit").first()
    staff_unit = (staff_profile.unit or "").strip() if staff_profile else ""
    allowed_specs = [c[0] for c in specialization_dropdown_choices_for_unit(staff_unit)]
    can_create_curriculum_plan = bool(allowed_specs)

    plans_qs = CurriculumPlan.objects.order_by("specialization", "curriculum_version")
    if allowed_specs:
        plans = list(plans_qs.filter(specialization__in=allowed_specs))
    else:
        plans = []

    selected_plan = None
    selected_plan_id = request.GET.get("plan")
    if selected_plan_id:
        candidate = CurriculumPlan.objects.filter(pk=selected_plan_id).first()
        if candidate:
            if not allowed_specs:
                messages.warning(
                    request,
                    "Your staff unit has no program specializations configured for curriculum management.",
                )
            elif candidate.specialization not in allowed_specs:
                messages.warning(request, "That curriculum plan is outside your unit's scope.")
            else:
                selected_plan = candidate
    if selected_plan is None and plans:
        selected_plan = plans[0]

    plan_form = None
    new_course_form = None

    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "create_plan":
                if not can_create_curriculum_plan:
                    messages.error(
                        request,
                        "You cannot create a curriculum plan for your unit (no program specializations are configured for it).",
                    )
                    return redirect(request.path)
                plan_form = CurriculumPlanForm(request.POST, prefix="plan", staff_unit=staff_unit)
                if plan_form.is_valid():
                    plan = plan_form.save(commit=False)
                    plan.created_by = request.user
                    plan.updated_by = request.user
                    plan.save()
                    log_policy_audit(
                        action=RuleAuditLog.ACTION_CREATED,
                        actor=request.user,
                        entity_type="curriculum_plan",
                        entity_id=str(plan.pk),
                        old_value={},
                        new_value={
                            "specialization": plan.specialization,
                            "curriculum_version": plan.curriculum_version,
                            "active": plan.active,
                        },
                        notes="Curriculum plan created.",
                    )
                    messages.success(request, "Curriculum plan created.")
                    return redirect(f"{request.path}?plan={plan.pk}")
            elif action in {"add_course", "update_course"}:
                plan = get_object_or_404(CurriculumPlan, pk=request.POST.get("plan_id"))
                if not _curriculum_plan_in_staff_scope(plan, allowed_specs):
                    messages.error(request, "You cannot modify that curriculum plan.")
                    return redirect(request.path)
                instance = None
                prefix = "new-course"
                if action == "update_course":
                    instance = get_object_or_404(CurriculumPlanCourse, pk=request.POST.get("plan_course_id"), plan=plan)
                    prefix = f"course-{instance.pk}"
                form = CurriculumPlanCourseForm(request.POST, instance=instance, prefix=prefix)
                if form.is_valid():
                    old_snapshot = {
                        "course_id": instance.course_id if instance else None,
                        "level_bucket": instance.level_bucket if instance else "",
                        "recommended_semester": instance.recommended_semester if instance else "",
                        "requirement_type": instance.requirement_type if instance else "",
                        "active": instance.active if instance else None,
                    } if instance else {}
                    plan_course = form.save(commit=False)
                    plan_course.plan = plan
                    plan_course.save()
                    log_policy_audit(
                        action=RuleAuditLog.ACTION_UPDATED if instance else RuleAuditLog.ACTION_CREATED,
                        actor=request.user,
                        entity_type="curriculum_plan_course",
                        entity_id=str(plan_course.pk),
                        old_value=old_snapshot,
                        new_value={
                            "course_id": plan_course.course_id,
                            "level_bucket": plan_course.level_bucket,
                            "recommended_semester": plan_course.recommended_semester,
                            "requirement_type": plan_course.requirement_type,
                            "active": plan_course.active,
                        },
                        notes="Curriculum mapping saved.",
                    )
                    messages.success(request, "Curriculum mapping saved.")
                    return redirect(f"{request.path}?plan={plan.pk}")
                else:
                    if action == "add_course":
                        new_course_form = form
                        selected_plan = plan
            elif action == "delete_course":
                plan_course = get_object_or_404(CurriculumPlanCourse, pk=request.POST.get("plan_course_id"))
                plan = plan_course.plan
                if not _curriculum_plan_in_staff_scope(plan, allowed_specs):
                    messages.error(request, "You cannot modify that curriculum plan.")
                    return redirect(request.path)
                plan_id = plan_course.plan_id
                old_snapshot = {
                    "course_id": plan_course.course_id,
                    "level_bucket": plan_course.level_bucket,
                    "recommended_semester": plan_course.recommended_semester,
                }
                plan_course.delete()
                log_policy_audit(
                    action=RuleAuditLog.ACTION_DELETED,
                    actor=request.user,
                    entity_type="curriculum_plan_course",
                    entity_id=request.POST.get("plan_course_id", ""),
                    old_value=old_snapshot,
                    new_value={},
                    notes="Curriculum mapping deleted.",
                )
                messages.success(request, "Curriculum mapping deleted.")
                return redirect(f"{request.path}?plan={plan_id}")
            elif action == "save_meta":
                plan = get_object_or_404(CurriculumPlan, pk=request.POST.get("plan_id"))
                if not _curriculum_plan_in_staff_scope(plan, allowed_specs):
                    messages.error(request, "You cannot modify that curriculum plan.")
                    return redirect(request.path)
                plan_course = get_object_or_404(CurriculumPlanCourse.objects.select_related("course"), pk=request.POST.get("plan_course_id"), plan=plan)
                if not plan_course.course_id:
                    messages.error(request, "Advising metadata is only available after the course exists in the catalog.")
                    return redirect(f"{request.path}?plan={plan.pk}")
                meta = ensure_course_advising_meta(plan_course.course, actor=request.user)
                form = CourseAdvisingMetaForm(request.POST, instance=meta, prefix=f"meta-{plan_course.pk}")
                if form.is_valid():
                    old_snapshot = {
                        "offered_in_fall": meta.offered_in_fall,
                        "offered_in_spring": meta.offered_in_spring,
                        "offered_in_summer": meta.offered_in_summer,
                        "progression_category": meta.progression_category,
                        "advisory_tags": meta.advisory_tags,
                        "manual_removed_tags": meta.manual_removed_tags,
                        "manual_notes": meta.manual_notes,
                    }
                    meta = form.save(commit=False)
                    meta.course = plan_course.course
                    meta.advisory_tags = form.cleaned_data["advisory_tags_text"]
                    meta.manual_removed_tags = form.cleaned_data["manual_removed_tags_text"]
                    meta.manual_notes = form.cleaned_data["manual_notes"]
                    meta.future_flags = form.cleaned_data["future_flags_text"]
                    meta.updated_by = request.user
                    meta.save()
                    log_policy_audit(
                        action=RuleAuditLog.ACTION_UPDATED if old_snapshot else RuleAuditLog.ACTION_CREATED,
                        actor=request.user,
                        entity_type="course_advising_meta",
                        entity_id=str(meta.pk),
                        old_value=old_snapshot,
                        new_value={
                            "offered_in_fall": meta.offered_in_fall,
                            "offered_in_spring": meta.offered_in_spring,
                            "offered_in_summer": meta.offered_in_summer,
                            "progression_category": meta.progression_category,
                            "advisory_tags": meta.advisory_tags,
                            "manual_removed_tags": meta.manual_removed_tags,
                            "manual_notes": meta.manual_notes,
                        },
                        notes="Course advising metadata saved.",
                    )
                    messages.success(request, f"Advising metadata saved for {plan_course.entry_code}.")
                    return redirect(f"{request.path}?plan={plan.pk}")
        except Exception as exc:
            messages.error(request, str(exc))

    if plan_form is None:
        plan_form = CurriculumPlanForm(prefix="plan", staff_unit=staff_unit)
    plan_courses = list(
        selected_plan.plan_courses.select_related("course", "equivalent_course", "replacement_course").order_by(
            "level_bucket", "display_order", "planned_course_code", "pk"
        )
    ) if selected_plan else []
    course_forms = []
    for plan_course in plan_courses:
        meta_form = None
        if plan_course.course_id:
            meta = ensure_course_advising_meta(plan_course.course)
            meta_form = CourseAdvisingMetaForm(instance=meta, prefix=f"meta-{plan_course.pk}")
        course_forms.append(
            {
                "plan_course": plan_course,
                "course_form": CurriculumPlanCourseForm(instance=plan_course, prefix=f"course-{plan_course.pk}"),
                "meta_form": meta_form,
            }
        )
    if new_course_form is None:
        new_course_form = CurriculumPlanCourseForm(prefix="new-course")
    selected_plan_courses = plan_courses

    # Board-style grouping: stable level order, stable semester order.
    level_order = [
        CurriculumPlanCourse.LEVEL_BUCKET_DFY,
        CurriculumPlanCourse.LEVEL_BUCKET_DSY,
        CurriculumPlanCourse.LEVEL_BUCKET_ADV_DIPLOMA,
        CurriculumPlanCourse.LEVEL_BUCKET_BACHELOR,
    ]
    semester_order = [
        CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
        CurriculumPlanCourse.SEMESTER_IN_LEVEL_2,
    ]
    grouped: dict[str, dict[str, list[dict]]] = {}
    for item in course_forms:
        pc = item["plan_course"]
        level = (pc.level_bucket or "").strip() or "Other"
        sem = (pc.board_semester_group_key() or "").strip() or "OTHER"
        grouped.setdefault(level, {}).setdefault(sem, []).append(item)

    board_levels: list[dict] = []
    for level in level_order:
        if level not in grouped:
            continue
        semesters = []
        for sem in semester_order:
            rows = grouped[level].get(sem) or []
            if rows:
                semesters.append({"semester_key": sem, "semester_label": dict(CurriculumPlanCourse.SEMESTER_IN_LEVEL_CHOICES).get(sem, sem), "rows": rows})
        # Include OTHER bucket last (only if present)
        other_rows = grouped[level].get("OTHER") or []
        if other_rows:
            semesters.append({"semester_key": "OTHER", "semester_label": "Other", "rows": other_rows})
        if semesters:
            board_levels.append({"level_key": level, "level_label": level, "semesters": semesters})
    # Any unknown levels not in strict order (still render, but last).
    for level in sorted([k for k in grouped.keys() if k not in level_order]):
        semesters = []
        for sem in semester_order:
            rows = grouped[level].get(sem) or []
            if rows:
                semesters.append({"semester_key": sem, "semester_label": dict(CurriculumPlanCourse.SEMESTER_IN_LEVEL_CHOICES).get(sem, sem), "rows": rows})
        other_rows = grouped[level].get("OTHER") or []
        if other_rows:
            semesters.append({"semester_key": "OTHER", "semester_label": "Other", "rows": other_rows})
        if semesters:
            board_levels.append({"level_key": level, "level_label": level, "semesters": semesters})

    return render(
        request,
        "advising/curriculum_management.html",
        {
            "plans": plans,
            "selected_plan": selected_plan,
            "selected_plan_courses": selected_plan_courses,
            "plan_form": plan_form,
            "new_course_form": new_course_form,
            "course_forms": course_forms,
            "board_levels": board_levels,
            "can_create_curriculum_plan": can_create_curriculum_plan,
            "curriculum_staff_unit": staff_unit,
        },
    )


@login_required
def advising_projection_engine_settings(request):
    """Registrar / policy managers: edit global defaults and/or per-unit projection parameters."""
    _guard(request.user)
    if not user_may_manage_advising_policy(request.user):
        raise PermissionDenied("You do not have permission to edit projection engine settings.")

    global_settings = get_projection_settings()
    profile = StaffProfile.objects.filter(user=request.user).only("unit", "department").first()
    my_unit = resolve_unit_for_org_chart((profile.unit or "").strip()) if profile else ""
    can_edit_global = bool(
        request.user.is_superuser or user_effective_role_in(request.user, "REGISTRAR", "ADMIN")
    )

    all_unit_names = sorted({u for units in UNITS_BY_DEPARTMENT.values() for u in units})
    selected_unit = (request.GET.get("unit") or "").strip() or my_unit
    if selected_unit not in all_unit_names and all_unit_names:
        selected_unit = all_unit_names[0]

    unit_instance = None
    if my_unit and not can_edit_global:
        selected_unit = my_unit
    if selected_unit:
        unit_instance, _ = UnitProjectionSettings.objects.get_or_create(
            unit=selected_unit,
            defaults={
                "minimum_target_credits": global_settings.minimum_target_credits,
                "normal_target_credits": global_settings.normal_target_credits,
                "upper_caution_credits": global_settings.upper_caution_credits,
                "max_recommended_courses_per_student": global_settings.max_recommended_courses_per_student,
                "include_failed_repeats_first": global_settings.include_failed_repeats_first,
                "include_mixed_level_if_allowed": global_settings.include_mixed_level_if_allowed,
            },
        )

    global_form = ProjectionSettingsForm(instance=global_settings, prefix="global")
    unit_form = (
        UnitProjectionSettingsForm(instance=unit_instance, prefix="unit")
        if unit_instance
        else None
    )

    if request.method == "POST":
        which = request.POST.get("which")
        if which == "global" and can_edit_global:
            global_form = ProjectionSettingsForm(request.POST, instance=global_settings, prefix="global")
            if global_form.is_valid():
                obj = global_form.save(commit=False)
                obj.updated_by = request.user
                obj.save()
                messages.success(request, "Global projection defaults updated.")
                return redirect("advising_projection_engine_settings")
        elif which == "unit" and unit_instance:
            unit_form = UnitProjectionSettingsForm(request.POST, instance=unit_instance, prefix="unit")
            if unit_form.is_valid():
                obj = unit_form.save(commit=False)
                if not can_edit_global:
                    obj.unit = my_unit
                obj.updated_by = request.user
                obj.save()
                messages.success(request, f"Projection settings for {obj.unit} saved.")
                return redirect(f"{reverse('advising_projection_engine_settings')}?unit={obj.unit}")

    return render(
        request,
        "advising/projection_engine_settings.html",
        {
            "global_form": global_form,
            "unit_form": unit_form,
            "can_edit_global": can_edit_global,
            "all_unit_names": all_unit_names,
            "selected_unit": selected_unit,
            "my_unit": my_unit,
        },
    )


@login_required
def advising_policy_audit_history(request):
    _guard_policy_manager(request.user)
    logs = RuleAuditLog.objects.select_related("actor", "policy_version", "rule_value").order_by("-created_at", "-id")[:200]
    return render(
        request,
        "advising/policy_audit_history.html",
        {
            "logs": logs,
        },
    )
