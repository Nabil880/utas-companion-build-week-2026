from __future__ import annotations

import json
import logging
from collections import defaultdict
from decimal import Decimal
from io import BytesIO
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

from django.db import IntegrityError
from django.db import transaction
from django.db.models import Count
from django.db.models import Prefetch
from django.http import HttpResponse
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.staff_org import resolve_unit_for_org_chart
from apps.accounts.role_resolution import get_effective_role_key
from apps.catalog.models import AcademicTermSequence
from apps.catalog.models import Course

from .advising_profile_resolution import profile_is_valid_for_projection
from .access import projection_runs_for_user
from .access import projection_advisor_unit, user_may_submit_projection_run
from .ai_services import mark_student_ai_outputs_stale
from .course_profile_services import course_advising_profile_service
from .models import (
    AdvisingStudentProfile,
    ProjectionOverrideLog,
    ProjectionRun,
    ProjectionRunSubmission,
    ProjectionSettings,
    RegistrarProjectionRequest,
    StudentProjection,
    StudentProjectionExclusion,
    StudentProjectionItem,
    StudentRuleEvaluationRun,
    UnitProjectionSettings,
)
from .policy_registry import DEFAULT_POLICY_PACK_CODE
from .policy_services import get_active_policy_version
from .projection_engine import (
    canonical_projection_course_code,
    config_from_settings,
    config_to_dict,
    generate_advisor_projection_batch,
    generate_student_projection,
)

logger = logging.getLogger(__name__)

PROJECTION_CURRENT_SEMESTER_NUMBER = 69

REASON_MANUAL_ADVISOR_OVERRIDE = StudentProjectionItem.REASON_MANUAL_ADVISOR_OVERRIDE

EXCLUSION_BLOCKED_PREREQUISITE = StudentProjectionExclusion.REASON_BLOCKED_PREREQUISITE
EXCLUSION_BLOCKED_PROGRESS_RULE = StudentProjectionExclusion.REASON_BLOCKED_PROGRESS_RULE
EXCLUSION_BLOCKED_MIXING_RULE = StudentProjectionExclusion.REASON_BLOCKED_MIXING_RULE


def _projection_request_matches_term(request_obj: RegistrarProjectionRequest, target_term: str) -> bool:
    return request_obj.target_term_label in {ProjectionRun.TERM_ANY, target_term}


def _staff_profile_for_user(user):
    if not user or not getattr(user, "is_authenticated", False):
        return None
    return StaffProfile.objects.filter(user=user).first()


def projection_request_scope_for_user(user) -> dict[str, str]:
    profile = _staff_profile_for_user(user)
    role = get_effective_role_key(user)
    unit = resolve_unit_for_org_chart((profile.unit or "").strip()) if profile else ""
    department = (profile.department or "").strip() if profile else ""
    if role == "DEPT_REGISTRAR":
        return {
            "role": role,
            "scope_level": RegistrarProjectionRequest.SCOPE_DEPARTMENT,
            "target_unit": "",
            "target_department": department,
            "label": department or "Department scope",
        }
    return {
        "role": role or "",
        "scope_level": RegistrarProjectionRequest.SCOPE_UNIT,
        "target_unit": unit,
        "target_department": department,
        "label": unit or "Unit scope",
    }


def registrar_projection_requests_for_user(user):
    qs = RegistrarProjectionRequest.objects.all()
    if user and getattr(user, "is_superuser", False):
        return qs.order_by("-created_at", "-id")
    scope = projection_request_scope_for_user(user)
    if scope["scope_level"] == RegistrarProjectionRequest.SCOPE_DEPARTMENT:
        return qs.filter(target_department=scope["target_department"]).order_by("-created_at", "-id")
    return qs.filter(
        scope_level=RegistrarProjectionRequest.SCOPE_UNIT,
        target_unit=scope["target_unit"],
    ).order_by("-created_at", "-id")


def registrar_projection_submissions_for_user(user):
    qs = ProjectionRunSubmission.objects.select_related("request", "advisor", "projection_run")
    if user and getattr(user, "is_superuser", False):
        return qs.order_by("-submitted_at", "-id")
    request_ids = registrar_projection_requests_for_user(user).values_list("pk", flat=True)
    return qs.filter(request_id__in=request_ids).order_by("-submitted_at", "-id")


def _advisor_profile_scope_filter(unit: str, department: str):
    from django.db.models import Q

    q = Q()
    if unit:
        q |= Q(advisor__staff_profile__unit=unit)
    if department:
        q |= Q(advisor__staff_profile__department=department)
    return q


def active_projection_requests_for_advisor(user, *, target_term: str | None = None):
    profile = _staff_profile_for_user(user)
    unit = resolve_unit_for_org_chart((profile.unit or "").strip()) if profile else ""
    department = (profile.department or "").strip() if profile else ""
    qs = RegistrarProjectionRequest.objects.filter(status=RegistrarProjectionRequest.STATUS_OPEN)
    if target_term:
        qs = qs.filter(target_term_label=target_term)
    if user and getattr(user, "is_superuser", False):
        return qs.order_by("-created_at", "-id")
    from django.db.models import Q

    return qs.filter(
        Q(scope_level=RegistrarProjectionRequest.SCOPE_UNIT, target_unit=unit)
        | Q(scope_level=RegistrarProjectionRequest.SCOPE_DEPARTMENT, target_department=department)
    ).order_by("-created_at", "-id")


def unit_filter(unit: str):
    from django.db.models import Q

    return Q(target_unit="") | Q(target_unit=unit)


def current_projection_context_for_user(user=None) -> dict[str, Any]:
    """
    Derive the Course Projections workflow term context from the institutional term sequence.

    This workflow uses the known institutional semester number, not per-advisee
    transcript labels, so stale imported labels cannot reverse current/target terms.
    Summer is intentionally skipped as the default projection target.
    """
    warning = ""
    current_row = AcademicTermSequence.objects.filter(
        is_active=True,
        semester_number=PROJECTION_CURRENT_SEMESTER_NUMBER,
    ).first()
    if not current_row:
        warning = (
            f"Current projection semester #{PROJECTION_CURRENT_SEMESTER_NUMBER} could not be found in AcademicTermSequence; "
            "using the earliest active regular term available as a fallback."
        )
    if current_row:
        target_row = (
            AcademicTermSequence.objects.filter(
                is_active=True,
                semester_number__gt=current_row.semester_number,
                term_code__in=(ProjectionRun.TERM_FALL, ProjectionRun.TERM_SPRING),
            )
            .order_by("semester_number")
            .first()
        )
    else:
        target_row = (
            AcademicTermSequence.objects.filter(
                is_active=True,
                term_code__in=(ProjectionRun.TERM_FALL, ProjectionRun.TERM_SPRING),
            )
            .order_by("semester_number")
            .first()
        )
    if not target_row:
        target_code = ProjectionRun.TERM_FALL
        target_label = "Fall"
        warning = warning or "Projection target semester could not be resolved from AcademicTermSequence; Fall is used as a safe regular-semester fallback."
    else:
        target_code = target_row.term_code
        target_label = target_row.term_label
    return {
        "current_term_label": current_row.term_label if current_row else "",
        "current_term_code": current_row.term_code if current_row else "",
        "target_term_code": target_code,
        "target_term_label": target_label,
        "warning": warning,
    }


def projection_request_summary_rows(requests) -> list[dict[str, Any]]:
    rows = []
    counts = {
        row["request_id"]: row
        for row in ProjectionRunSubmission.objects.filter(request__in=requests)
        .values("request_id")
        .annotate(total=Count("id"))
    }
    status_counts: dict[int, dict[str, int]] = defaultdict(dict)
    for row in (
        ProjectionRunSubmission.objects.filter(request__in=requests)
        .values("request_id", "status")
        .annotate(total=Count("id"))
    ):
        status_counts[row["request_id"]][row["status"]] = row["total"]
    for req in requests:
        total = counts.get(req.pk, {}).get("total", 0)
        expected = total
        rows.append(
            {
                "request": req,
                "expected_advisors": expected,
                "submitted": status_counts.get(req.pk, {}).get(ProjectionRunSubmission.STATUS_SUBMITTED, 0),
                "returned": status_counts.get(req.pk, {}).get(ProjectionRunSubmission.STATUS_RETURNED, 0),
                "accepted": status_counts.get(req.pk, {}).get(ProjectionRunSubmission.STATUS_ACCEPTED, 0),
                "pending": max(expected - total, 0),
                "total_submissions": total,
            }
        )
    return rows


def projection_submission_context(*, user, run: ProjectionRun | None = None) -> dict[str, Any]:
    target_term = run.target_term if run else None
    active_request = active_projection_requests_for_advisor(user, target_term=target_term).first()
    submission = None
    can_submit = False
    reason = ""
    if active_request and run:
        submission = ProjectionRunSubmission.objects.filter(request=active_request, advisor=run.advisor).first()
        if submission and submission.status == ProjectionRunSubmission.STATUS_RETURNED:
            if not user_may_submit_projection_run(user):
                reason = "Only standard advisor submitters can resubmit projection runs."
            elif run.advisor_id != getattr(user, "id", None) and not getattr(user, "is_superuser", False):
                reason = "Only the run advisor can resubmit this projection run."
            else:
                can_submit = True
                reason = "Returned submission can be resubmitted with this run."
        elif submission:
            reason = "This request already has a submission for this advisor."
        elif not user_may_submit_projection_run(user):
            reason = "Only standard advisor submitters can submit projection runs."
        elif run.advisor_id != getattr(user, "id", None) and not getattr(user, "is_superuser", False):
            reason = "Only the run advisor can submit this projection run."
        elif not _projection_request_matches_term(active_request, run.target_term):
            reason = "The active request does not match this run target term."
        else:
            can_submit = True
    elif active_request:
        reason = "Generate or open a matching projection run to submit."
    else:
        reason = "Projection drafting is available. Submission opens when the registrar creates a request."
    return {
        "active_projection_request": active_request,
        "projection_submission": submission,
        "can_submit_projection": can_submit,
        "projection_submit_block_reason": reason,
    }


def _append_submission_activity(submission: ProjectionRunSubmission, *, action: str, actor, note: str = "", run: ProjectionRun | None = None) -> None:
    log = list(submission.activity_log_json or [])
    log.append(
        {
            "action": action,
            "actor_id": getattr(actor, "id", None),
            "actor_username": getattr(actor, "username", ""),
            "at": timezone.now().isoformat(),
            "projection_run_id": (run or submission.projection_run).pk if (run or submission.projection_run_id) else None,
            "note": note,
        }
    )
    submission.activity_log_json = log


def build_submission_snapshot(submission: ProjectionRunSubmission) -> dict[str, Any]:
    """Frozen submission-side representation used for registrar review and accepted aggregation."""
    run = submission.projection_run
    students = []
    projections = (
        run.student_projections.select_related("student", "curriculum_plan", "evaluation_run")
        .prefetch_related("items__course", "exclusions")
        .order_by("student__student_name", "student__student_id")
    )
    for projection in projections:
        st = projection.student
        next_courses = []
        for item in projection.items.filter(included=True, manually_removed=False).select_related("course").order_by("sort_order", "course__code"):
            next_courses.append(
                {
                    "course_code": item.course.code,
                    "course_title": item.course.title,
                    "credits": str(_decimal(item.credits or item.course.credit_hours)),
                    "source_bucket": item.source_bucket,
                    "reason_code": item.reason_code,
                    "reason_text": item.reason_text,
                    "warning_flags": list(item.warning_flags_json or []),
                    "course_state": "next_semester",
                    "manually_added": item.manually_added,
                    "metadata": item.metadata_json or {},
                }
            )
        blocked_deferred = []
        for ex in projection.exclusions.all().order_by("sort_order", "course_code", "id"):
            blocked_deferred.append(
                {
                    "course_code": ex.course_code,
                    "course_title": ex.course_title,
                    "source_bucket": ex.source_bucket,
                    "reason_code": ex.reason_code,
                    "reason_text": ex.reason_text,
                    "warning_flags": list(ex.warning_flags_json or []),
                }
            )
        engine_payload = projection.engine_payload_json or {}
        students.append(
            {
                "student_id": st.student_id,
                "student_name": st.student_name or "",
                "academic_level": st.academic_level or st.level or "",
                "specialization": st.specialization or st.program or "",
                "projection_id": projection.pk,
                "recommendation_status": projection.recommendation_status,
                "recommendation_reasoning": projection.recommendation_reasoning,
                "warning_flags": list(projection.warning_flags_json or []),
                "rule_flags": list(projection.rule_flags_json or []),
                "candidate_summary": projection.candidate_summary_json or {},
                "projected_courses": next_courses,
                "blocked_deferred": blocked_deferred,
                "engine_predicted_courses": engine_payload.get("predicted_courses") or [],
            }
        )
    return {
        "schema_version": 1,
        "snapshot_source": "ProjectionRunSubmission",
        "created_at": timezone.now().isoformat(),
        "request": {
            "id": submission.request_id,
            "title": submission.request.title,
            "target_term_label": submission.request.target_term_label,
            "target_unit": submission.request.target_unit,
            "target_academic_year": submission.request.target_academic_year,
        },
        "advisor": {
            "id": submission.advisor_id,
            "username": submission.advisor.username,
            "name": submission.advisor.get_full_name() or submission.advisor.username,
        },
        "run": {
            "id": run.pk,
            "target_term": run.target_term,
            "generated_at": run.generated_at.isoformat() if run.generated_at else "",
            "curriculum_versions": run.curriculum_versions_json or {},
            "engine_config": run.engine_config_json or {},
        },
        "students": students,
    }


def refresh_submission_snapshot(*, submission: ProjectionRunSubmission, actor=None, action: str = "snapshot_refreshed") -> ProjectionRunSubmission:
    submission.snapshot_json = build_submission_snapshot(submission)
    submission.snapshot_refreshed_at = timezone.now()
    if actor is not None:
        _append_submission_activity(submission, action=action, actor=actor, run=submission.projection_run)
    submission.save(update_fields=["snapshot_json", "snapshot_refreshed_at", "activity_log_json"])
    return submission


@transaction.atomic
def submit_projection_run_to_active_request(*, user, run: ProjectionRun) -> ProjectionRunSubmission:
    ctx = projection_submission_context(user=user, run=run)
    request_obj = ctx["active_projection_request"]
    if not request_obj:
        raise ValueError("No active registrar projection request matches this run.")
    if not ctx["can_submit_projection"]:
        raise ValueError(ctx["projection_submit_block_reason"] or "This projection run is not eligible for submission.")
    existing = ProjectionRunSubmission.objects.select_for_update().filter(request=request_obj, advisor=run.advisor).first()
    if existing:
        if existing.status != ProjectionRunSubmission.STATUS_RETURNED:
            raise ValueError("This projection request already has a submission for this advisor.")
        existing.projection_run = run
        existing.status = ProjectionRunSubmission.STATUS_SUBMITTED
        existing.submitted_at = timezone.now()
        existing.reviewed_at = None
        existing.reviewed_by = None
        existing.return_note = ""
        _append_submission_activity(existing, action="resubmitted", actor=user, run=run)
        existing.snapshot_json = build_submission_snapshot(existing)
        existing.snapshot_refreshed_at = timezone.now()
        existing.save(
            update_fields=[
                "projection_run",
                "status",
                "submitted_at",
                "reviewed_at",
                "reviewed_by",
                "return_note",
                "activity_log_json",
                "snapshot_json",
                "snapshot_refreshed_at",
            ]
        )
        return existing
    try:
        submission = ProjectionRunSubmission.objects.create(
            request=request_obj,
            advisor=run.advisor,
            projection_run=run,
            status=ProjectionRunSubmission.STATUS_SUBMITTED,
        )
        _append_submission_activity(submission, action="submitted", actor=user, run=run)
        submission.snapshot_json = build_submission_snapshot(submission)
        submission.snapshot_refreshed_at = timezone.now()
        submission.save(update_fields=["activity_log_json", "snapshot_json", "snapshot_refreshed_at"])
        return submission
    except IntegrityError as exc:
        raise ValueError("This projection request already has a submission for this advisor or run.") from exc


@transaction.atomic
def return_projection_submission(*, submission: ProjectionRunSubmission, actor, note: str) -> ProjectionRunSubmission:
    note = (note or "").strip()
    if not note:
        raise ValueError("Return note is required.")
    submission = ProjectionRunSubmission.objects.select_for_update().get(pk=submission.pk)
    submission.status = ProjectionRunSubmission.STATUS_RETURNED
    submission.reviewed_at = timezone.now()
    submission.reviewed_by = actor
    submission.return_note = note
    _append_submission_activity(submission, action="returned", actor=actor, note=note)
    submission.save(update_fields=["status", "reviewed_at", "reviewed_by", "return_note", "activity_log_json"])
    return submission


@transaction.atomic
def accept_projection_submission(*, submission: ProjectionRunSubmission, actor, note: str = "") -> ProjectionRunSubmission:
    submission = ProjectionRunSubmission.objects.select_for_update().get(pk=submission.pk)
    submission.snapshot_json = build_submission_snapshot(submission)
    submission.snapshot_refreshed_at = timezone.now()
    submission.status = ProjectionRunSubmission.STATUS_ACCEPTED
    submission.reviewed_at = timezone.now()
    submission.reviewed_by = actor
    _append_submission_activity(submission, action="accepted", actor=actor, note=(note or "").strip())
    submission.save(update_fields=["snapshot_json", "snapshot_refreshed_at", "status", "reviewed_at", "reviewed_by", "activity_log_json"])
    return submission


def run_is_accepted_submission(run: ProjectionRun) -> bool:
    return ProjectionRunSubmission.objects.filter(
        projection_run=run,
        status=ProjectionRunSubmission.STATUS_ACCEPTED,
    ).exists()


def _decimal(value) -> Decimal:
    if value is None:
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def get_projection_settings() -> ProjectionSettings:
    settings, _ = ProjectionSettings.objects.get_or_create(
        code="DEFAULT",
        defaults={
            "minimum_target_credits": 9,
            "normal_target_credits": 12,
            "upper_caution_credits": 15,
        },
    )
    return settings


def resolve_projection_engine_settings_for_user(user) -> ProjectionSettings | UnitProjectionSettings:
    """
    Unit-specific overrides (UnitProjectionSettings) when present; otherwise global DEFAULT.
    Used when generating projections for an advisor's students.
    """
    defaults = get_projection_settings()
    if not user or not getattr(user, "is_authenticated", False):
        return defaults
    profile = StaffProfile.objects.filter(user=user).only("unit").first()
    unit = resolve_unit_for_org_chart((profile.unit or "").strip()) if profile else ""
    if not unit:
        return defaults
    row = UnitProjectionSettings.objects.filter(unit=unit).first()
    return row if row else defaults


def merged_current_registration_rows_for_profile(
    profile: AdvisingStudentProfile, *, limit_raw: int = 240, limit_out: int = 80
) -> list[dict[str, Any]]:
    """
    Single source for workspace + projection UI: timetable rows merged by canonical course code
    (theory/lab/practical splits and legacy duplicates).
    """
    from .timetable_import import merge_current_registration_row_dicts

    reg_raw = list(
        profile.current_registrations.order_by("course_code", "pk").values(
            "course_code", "course_title", "section", "session_slots", "term_label"
        )[:limit_raw]
    )
    return merge_current_registration_row_dicts(reg_raw)[:limit_out]


def projection_dashboard_engine_context(user):
    """
    Context for the projections hub: effective row used for generation plus global defaults and labels.

    Saving global defaults alone does not change batches when a unit-specific override exists — callers
    should surface ``projection_engine_settings_source`` so staff see which row is effective.
    """
    global_defaults = get_projection_settings()
    effective = resolve_projection_engine_settings_for_user(user)
    uses_unit = isinstance(effective, UnitProjectionSettings)
    unit_key = effective.unit if uses_unit else ""
    differs_from_global = False
    if uses_unit:
        differs_from_global = (
            effective.minimum_target_credits != global_defaults.minimum_target_credits
            or effective.normal_target_credits != global_defaults.normal_target_credits
            or effective.upper_caution_credits != global_defaults.upper_caution_credits
            or effective.max_recommended_courses_per_student != global_defaults.max_recommended_courses_per_student
            or effective.include_failed_repeats_first != global_defaults.include_failed_repeats_first
            or effective.include_mixed_level_if_allowed != global_defaults.include_mixed_level_if_allowed
        )
    return {
        "engine_settings": effective,
        "global_projection_settings": global_defaults,
        "projection_engine_settings_source": "unit" if uses_unit else "global",
        "projection_engine_unit_key": unit_key,
        "projection_engine_differs_from_global": differs_from_global,
    }


def _confidence_type_for_projection(eng: dict) -> str:
    preds = eng.get("predicted_courses") or []
    if any(p.get("source_bucket") == StudentProjectionItem.SOURCE_FAILED_RECOVERY for p in preds):
        return StudentProjection.CONFIDENCE_RECOVERY
    status = eng.get("recommendation_status")
    if status in {"BLOCKED", "PENDING_DATA", "LIMITED"} or eng.get("confidence") == "ADVISOR_REVIEW":
        return StudentProjection.CONFIDENCE_REVIEW
    return StudentProjection.CONFIDENCE_STANDARD


def _build_exclusions_from_engine(eng: dict) -> list[dict]:
    out = []
    for b in eng.get("blocked_courses") or []:
        code = (b.get("course_code") or "").strip()
        if not code:
            continue
        c = Course.objects.filter(code=code).first()
        out.append(
            {
                "course": c,
                "course_code": code,
                "course_title": b.get("course_title", ""),
                "source_bucket": b.get("source_bucket", ""),
                "reason_code": b["block_reason_code"],
                "reason_text": b["block_reason_text"],
                "warnings": [],
            }
        )
    for d in eng.get("deferred_courses") or []:
        code = (d.get("course_code") or "").strip()
        c = Course.objects.filter(code=code).first() if code else None
        out.append(
            {
                "course": c,
                "course_code": code,
                "course_title": d.get("course_title", ""),
                "source_bucket": "",
                "reason_code": d.get("block_reason_code", StudentProjectionExclusion.REASON_DEFERRED_BELOW_PRIORITY),
                "reason_text": d.get("block_reason_text", ""),
                "warnings": [],
            }
        )
    return out


def _candidate_courses_for_student(*, student, target_term: str, settings=None):
    settings = settings or resolve_projection_engine_settings_for_user(student.advisor)
    cfg = config_from_settings(settings, target_term)
    eng = generate_student_projection(student=student, settings=settings, engine_config=cfg)
    context = eng["context"]
    evaluation_run = None
    if eng.get("evaluation_run_id"):
        evaluation_run = StudentRuleEvaluationRun.objects.filter(pk=eng["evaluation_run_id"]).select_related("policy_version").first()
    exclusions = _build_exclusions_from_engine(eng)
    confidence = _confidence_type_for_projection(eng)
    warning_flags = list(eng.get("warning_flags") or [])
    preds = eng.get("predicted_courses") or []
    return {
        "context": context,
        "evaluation_run": evaluation_run,
        "settings": settings,
        "engine": eng,
        "included": preds,
        "exclusions": exclusions,
        "confidence": confidence,
        "summary_text": (eng.get("recommendation_reasoning") or "").strip(),
        "warning_flags": warning_flags,
        "candidate_summary": eng.get("candidate_summary") or {},
        "input_fingerprint": eng["input_fingerprint"],
    }


@transaction.atomic
def generate_projection_run(*, advisor, target_term: str | None = None) -> ProjectionRun:
    students_all = list(
        AdvisingStudentProfile.objects.filter(advisor=advisor)
        .select_related("latest_transcript_artifact", "latest_import_batch")
        .order_by("student_name", "student_id")
    )
    skipped_invalid: list[dict[str, Any]] = []
    students: list[AdvisingStudentProfile] = []
    for s in students_all:
        ok, reason = profile_is_valid_for_projection(s)
        if ok:
            students.append(s)
        else:
            skipped_invalid.append(
                {"profile_pk": s.pk, "student_id": s.student_id, "reason": reason}
            )
    if skipped_invalid:
        logger.info(
            "generate_projection_run skipped %s incomplete profile(s) for advisor=%s: %s",
            len(skipped_invalid),
            getattr(advisor, "pk", advisor),
            skipped_invalid,
        )
    policy_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
    settings = resolve_projection_engine_settings_for_user(advisor)
    term = target_term or ProjectionRun.TERM_ANY
    engine_cfg = config_from_settings(settings, term)
    run = ProjectionRun.objects.create(
        advisor=advisor,
        target_term=term,
        policy_version=policy_version,
        settings=get_projection_settings(),
        engine_config_json=config_to_dict(engine_cfg),
    )

    curriculum_versions = {}
    warnings_count = 0
    blocked_count = 0

    for student in students:
        result = _candidate_courses_for_student(student=student, target_term=term, settings=settings)
        eng = result["engine"]
        context = result["context"]
        evaluation_run = result["evaluation_run"]
        if context.curriculum_plan:
            curriculum_versions[student.specialization or context.snapshot_data.get("specialization") or ""] = context.curriculum_plan.curriculum_version
        projection = StudentProjection.objects.create(
            run=run,
            student=student,
            policy_version=policy_version,
            curriculum_plan=context.curriculum_plan,
            evaluation_run=evaluation_run,
            confidence_type=result["confidence"],
            advisor_review_required=bool(result["warning_flags"]) or not result["included"],
            summary_text=result["summary_text"],
            warning_flags_json=result["warning_flags"],
            candidate_summary_json=result["candidate_summary"],
            input_fingerprint=result["input_fingerprint"],
            recommendation_status=eng.get("recommendation_status") or "",
            recommendation_reasoning=eng.get("recommendation_reasoning") or "",
            rule_flags_json=eng.get("rule_flags") or [],
            engine_payload_json={
                "predicted_courses": eng.get("predicted_courses") or [],
                "blocked_courses": eng.get("blocked_courses") or [],
                "deferred_courses": eng.get("deferred_courses") or [],
                "prerequisite_eval_snapshot": eng.get("prerequisite_eval_snapshot"),
                "baseline_policy_version_id": eng.get("baseline_policy_version_id"),
                "curriculum_version": eng.get("curriculum_version"),
                "optimistic_registered_credit_sources": eng.get("optimistic_registered_credit_sources") or [],
            },
        )
        items_to_create = []
        for index, row in enumerate(result["included"], start=1):
            code = (row.get("course_code") or "").strip()
            course = Course.objects.filter(code=code).first()
            if not course:
                logger.warning(
                    "Skipping projection item: catalog has no course %r (engine included it unexpectedly).",
                    code,
                )
                continue
            meta_payload = {
                k: v
                for k, v in row.items()
                if k
                not in {
                    "source_bucket",
                    "reason_code",
                    "reason_text",
                    "warning_codes",
                }
            }
            warn_list = list(row.get("warning_codes") or [])
            if "Offering metadata" in (row.get("short_reason") or ""):
                warn_list.append("Offering metadata missing for target term")
            items_to_create.append(
                StudentProjectionItem(
                    projection=projection,
                    course=course,
                    credits=course.credit_hours,
                    source_bucket=row["source_bucket"],
                    reason_code=row["reason_code"],
                    reason_text=row["reason_text"],
                    warning_flags_json=warn_list,
                    sort_order=index,
                    metadata_json=meta_payload,
                )
            )
        StudentProjectionItem.objects.bulk_create(items_to_create)
        StudentProjectionExclusion.objects.bulk_create(
            [
                StudentProjectionExclusion(
                    projection=projection,
                    course=exclusion["course"],
                    course_code=exclusion["course_code"],
                    course_title=exclusion["course_title"],
                    source_bucket=exclusion["source_bucket"],
                    reason_code=exclusion["reason_code"],
                    reason_text=exclusion["reason_text"],
                    warning_flags_json=exclusion["warnings"],
                    sort_order=index,
                )
                for index, exclusion in enumerate(result["exclusions"], start=1)
            ]
        )
        if result["warning_flags"]:
            warnings_count += 1
        if any(
            ex["reason_code"]
            in {
                EXCLUSION_BLOCKED_PROGRESS_RULE,
                EXCLUSION_BLOCKED_MIXING_RULE,
                StudentProjectionExclusion.REASON_BLOCKED_STUDY_DURATION,
            }
            for ex in result["exclusions"]
        ):
            blocked_count += 1

    run.curriculum_versions_json = curriculum_versions
    run.generation_summary_json = {
        "total_students": len(students),
        "profiles_considered": len(students_all),
        "profiles_skipped_invalid": skipped_invalid,
        "students_with_warnings": warnings_count,
        "students_blocked_by_policy": blocked_count,
        "engine_config": config_to_dict(engine_cfg),
        "projection_engine_label": "Projection Engine v2",
    }
    run.save(update_fields=["curriculum_versions_json", "generation_summary_json", "updated_at"])
    return run


def _projection_queryset(run: ProjectionRun):
    return run.student_projections.select_related(
        "student",
        "curriculum_plan",
        "evaluation_run",
    ).prefetch_related(
        "items__course",
        "exclusions",
        "override_logs__course",
    )


def _projection_queryset_for_aggregation(run: ProjectionRun):
    included_items = StudentProjectionItem.objects.filter(included=True, manually_removed=False).select_related("course")
    return run.student_projections.select_related("student").prefetch_related(
        Prefetch("items", queryset=included_items, to_attr="included_projection_items")
    )


def mark_projection_staleness(run: ProjectionRun) -> bool:
    changed = False
    for projection in _projection_queryset(run):
        result = _candidate_courses_for_student(student=projection.student, target_term=run.target_term)
        is_stale = result["input_fingerprint"] != projection.input_fingerprint
        if projection.stale != is_stale:
            projection.stale = is_stale
            projection.save(update_fields=["stale", "updated_at"])
            changed = True
    run_stale = run.student_projections.filter(stale=True).exists()
    if run.stale != run_stale:
        run.stale = run_stale
        run.save(update_fields=["stale", "updated_at"])
        changed = True
    return changed


def run_dashboard_summary(run: ProjectionRun | None):
    if run is not None and not isinstance(run, ProjectionRun):
        run = projection_runs_for_user(run).order_by("-generated_at").first()
    if not run:
        return None
    generated = run.generation_summary_json or {}
    reviewed = run.student_projections.filter(status__in=[StudentProjection.STATUS_REVIEWED, StudentProjection.STATUS_FINALIZED]).count()
    finalized = run.student_projections.filter(status=StudentProjection.STATUS_FINALIZED).count()
    return {
        "run": run,
        "total_students": generated.get("total_students") or run.student_projections.count(),
        "reviewed_count": reviewed,
        "finalized_count": finalized,
        "students_with_warnings": generated.get("students_with_warnings", 0),
        "students_blocked_by_policy": generated.get("students_blocked_by_policy", 0),
    }


def aggregate_projection_run(run: ProjectionRun):
    rows = defaultdict(lambda: {"count": 0, "status_breakdown": defaultdict(int), "source_breakdown": defaultdict(int), "credits": Decimal("0")})
    for projection in _projection_queryset_for_aggregation(run):
        for item in getattr(projection, "included_projection_items", []):
            key = canonical_projection_course_code((item.metadata_json or {}).get("course_code") or item.course.code)
            row = rows[key]
            row["course"] = item.course
            row["count"] += 1
            row["status_breakdown"][projection.status] += 1
            row["source_breakdown"][item.source_bucket] += 1
            row["credits"] += _decimal(item.credits or item.course.credit_hours)
    result = []
    for code in sorted(rows.keys()):
        row = rows[code]
        result.append(
            {
                "course_code": code,
                "title": row["course"].title,
                "specialization": row["course"].specialization or "—",
                "projected_student_count": row["count"],
                "status_breakdown": dict(row["status_breakdown"]),
                "source_breakdown": dict(row["source_breakdown"]),
                "total_credit_demand": f"{row['credits']:.2f}",
            }
        )
    return result


def aggregate_projection_run_registrar(run: ProjectionRun) -> list[dict]:
    """Course-demand summary with repeat / first-time / warning counts for registrar planning."""
    base_by_code = {row["course_code"]: row for row in aggregate_projection_run(run)}
    repeat_by_code: dict[str, int] = defaultdict(int)
    first_by_code: dict[str, int] = defaultdict(int)
    warn_by_code: dict[str, int] = defaultdict(int)
    for projection in _projection_queryset_for_aggregation(run):
        student_warn = bool(projection.warning_flags_json) or bool(projection.recommendation_status == "READY_WITH_WARNINGS")
        for item in getattr(projection, "included_projection_items", []):
            code = canonical_projection_course_code((item.metadata_json or {}).get("course_code") or item.course.code)
            is_repeat = item.source_bucket in {
                StudentProjectionItem.SOURCE_FAILED_RECOVERY,
                StudentProjectionItem.SOURCE_WITHDRAWN_RECOVERY,
                StudentProjectionItem.SOURCE_REPEAT_TO_IMPROVE,
            }
            if is_repeat:
                repeat_by_code[code] += 1
            else:
                first_by_code[code] += 1
            if student_warn:
                warn_by_code[code] += 1
    out = []
    for code in sorted(base_by_code.keys()):
        row = dict(base_by_code[code])
        row["predicted_repeat_count"] = repeat_by_code.get(code, 0)
        row["predicted_first_time_count"] = first_by_code.get(code, 0)
        row["warning_count"] = warn_by_code.get(code, 0)
        row["notes"] = ""
        out.append(row)
    return out


def aggregate_accepted_projection_submissions() -> list[dict]:
    """Accepted-only registrar demand from frozen submission snapshots."""
    rows: dict[str, dict[str, Any]] = {}
    submissions = ProjectionRunSubmission.objects.filter(
        status=ProjectionRunSubmission.STATUS_ACCEPTED,
    ).select_related("request", "advisor", "projection_run")
    for submission in submissions:
        snapshot = submission.snapshot_json or {}
        for student in snapshot.get("students") or []:
            student_warn = bool(student.get("warning_flags"))
            specialization = student.get("specialization") or ""
            for course in student.get("projected_courses") or []:
                code = (course.get("course_code") or "").strip()
                if not code:
                    continue
                row = rows.setdefault(
                    code,
                    {
                        "course_code": code,
                        "title": course.get("course_title") or code,
                        "course_title": course.get("course_title") or code,
                        "specialization": specialization,
                        "projected_student_count": 0,
                        "status_breakdown": defaultdict(int),
                        "source_breakdown": defaultdict(int),
                        "credits": Decimal("0"),
                        "predicted_repeat_count": 0,
                        "predicted_first_time_count": 0,
                        "warning_count": 0,
                        "notes": "Accepted submissions only",
                        "submission_ids": set(),
                    },
                )
                row["projected_student_count"] += 1
                row["status_breakdown"][submission.status] += 1
                source_bucket = course.get("source_bucket") or ""
                row["source_breakdown"][source_bucket] += 1
                row["credits"] += _decimal(course.get("credits") or 0)
                if source_bucket in {
                    StudentProjectionItem.SOURCE_FAILED_RECOVERY,
                    StudentProjectionItem.SOURCE_WITHDRAWN_RECOVERY,
                    StudentProjectionItem.SOURCE_REPEAT_TO_IMPROVE,
                }:
                    row["predicted_repeat_count"] += 1
                else:
                    row["predicted_first_time_count"] += 1
                if student_warn or course.get("warning_flags"):
                    row["warning_count"] += 1
                row["submission_ids"].add(submission.pk)

    out = []
    for code in sorted(rows):
        row = rows[code]
        submission_ids = row.pop("submission_ids")
        out.append(
            {
                **row,
                "status_breakdown": dict(row["status_breakdown"]),
                "source_breakdown": dict(row["source_breakdown"]),
                "total_credit_demand": f"{row['credits']:.2f}",
                "accepted_submission_count": len(submission_ids),
            }
        )
    return out


def build_student_course_matrix(run: ProjectionRun) -> dict:
    """Normalized matrix: student rows × course columns (1 = projected)."""
    codes = sorted(
        {
            item.course.code
            for projection in _projection_queryset(run)
            for item in projection.items.filter(included=True, manually_removed=False).select_related("course")
        }
    )
    rows_out = []
    for projection in _projection_queryset(run).order_by("student__student_name", "student__student_id"):
        codeset = {
            item.course.code
            for item in projection.items.filter(included=True, manually_removed=False).select_related("course")
        }
        rows_out.append(
            {
                "student_id": projection.student.student_id,
                "student_name": projection.student.student_name,
                "specialization": projection.student.specialization or "",
                "academic_level": projection.student.academic_level or projection.student.level or "",
                "course_flags": {c: (1 if c in codeset else 0) for c in codes},
            }
        )
    return {"course_columns": codes, "rows": rows_out}


def export_projection_run_matrix_xlsx(run: ProjectionRun) -> HttpResponse:
    matrix = build_student_course_matrix(run)
    cols = matrix["course_columns"]
    header = ["Student ID", "Student Name", "Specialization", "Level", *cols]
    body_rows = [header]
    if run.stale:
        body_rows.append(["STALE RUN — regenerate before use", "", "", ""] + [""] * len(cols))
    for row in matrix["rows"]:
        body_rows.append(
            [
                row["student_id"],
                row["student_name"],
                row["specialization"],
                row["academic_level"],
                *[row["course_flags"].get(c, 0) for c in cols],
            ]
        )
    xlsx = _build_xlsx(sheets=[("Student x Course", body_rows)])
    response = HttpResponse(xlsx, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="projection_run_{run.pk}_matrix.xlsx"'
    return response


def export_projection_run_registrar_aggregate_xlsx(run: ProjectionRun) -> HttpResponse:
    from .projection_review_presentation import build_registrar_demand_rows

    rows = [[
        "Course Code",
        "Course Title",
        "Specialization",
        "Predicted Student Count",
        "Predicted Repeat Count",
        "Predicted First-Time Count",
        "Warning Count",
        "Status Breakdown",
        "Source Breakdown",
        "Total Credit Demand",
        "Notes",
    ]]
    rows.append(["INFO", "Accepted submissions only", "", "", "", "", "", "", "", "", "Built from frozen submission snapshots."])
    for row in build_registrar_demand_rows(run):
        rows.append(
            [
                row["course_code"],
                row["title"],
                row["specialization"],
                row["projected_student_count"],
                row["predicted_repeat_count"],
                row["predicted_first_time_count"],
                row["warning_count"],
                json.dumps(row["status_breakdown"], sort_keys=True),
                json.dumps(row["source_breakdown"], sort_keys=True),
                row["total_credit_demand"],
                row["notes"],
            ]
        )
    body = _build_xlsx(sheets=[("Registrar Demand", rows)])
    response = HttpResponse(body, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="projection_run_{run.pk}_registrar_demand.xlsx"'
    return response


def enrich_projection_for_display(projection: StudentProjection) -> StudentProjection:
    from .projection_review_presentation import projection_item_notes

    active_items = list(projection.items.filter(included=True).select_related("course"))
    excluded_items = list(projection.exclusions.all())
    for ex in excluded_items:
        if ex.reason_code == StudentProjectionExclusion.REASON_BLOCKED_ENGLISH_GATE:
            ex.presentation_reason_title = "English advisory (legacy)"
            base = (ex.reason_text or "").strip()
            suffix = "Older runs stored this code as a block; English is advisory-only for current projections."
            ex.presentation_reason_detail = f"{base} — {suffix}" if base else suffix
        else:
            ex.presentation_reason_title = None
            ex.presentation_reason_detail = None
    profile_map = course_advising_profile_service.get_bulk_course_profiles([item.course for item in active_items])
    for item in active_items:
        item.course_profile = profile_map.get(item.course.code, {})
        item.review_notes = projection_item_notes(item)
    projection.active_items = active_items
    projection.projected_total_credits = sum((item.credits or item.course.credit_hours or 0) for item in active_items)
    projection.hidden_items = list(projection.items.filter(included=False).select_related("course"))
    projection.exclusion_rows = excluded_items
    projection.load_summary = course_advising_profile_service.summarize_semester_load([item.course for item in active_items])
    return projection


def _worksheet_xml(rows: list[list[str | int | float]]):
    def cell_ref(col_index: int, row_index: int) -> str:
        label = ""
        current = col_index
        while current:
            current, remainder = divmod(current - 1, 26)
            label = chr(65 + remainder) + label
        return f"{label}{row_index}"

    xml_rows = []
    for row_index, row in enumerate(rows, start=1):
        cells = []
        for col_index, value in enumerate(row, start=1):
            text = "" if value is None else str(value)
            escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            cells.append(f'<c r="{cell_ref(col_index, row_index)}" t="inlineStr"><is><t>{escaped}</t></is></c>')
        xml_rows.append(f'<row r="{row_index}">{"".join(cells)}</row>')
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(xml_rows)}</sheetData>'
        "</worksheet>"
    )


def _build_xlsx(*, sheets: list[tuple[str, list[list[str | int | float]]]]) -> bytes:
    workbook_xml = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>',
    ]
    workbook_rels = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
    ]
    content_types = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
    ]
    for index, (name, _rows) in enumerate(sheets, start=1):
        workbook_xml.append(f'<sheet name="{name}" sheetId="{index}" r:id="rId{index}"/>')
        workbook_rels.append(f'<Relationship Id="rId{index}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{index}.xml"/>')
        content_types.append(f'<Override PartName="/xl/worksheets/sheet{index}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
    workbook_xml.append("</sheets></workbook>")
    workbook_rels.append("</Relationships>")
    content_types.append("</Types>")

    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )

    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "".join(content_types))
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("xl/workbook.xml", "".join(workbook_xml))
        archive.writestr("xl/_rels/workbook.xml.rels", "".join(workbook_rels))
        for index, (_name, rows) in enumerate(sheets, start=1):
            archive.writestr(f"xl/worksheets/sheet{index}.xml", _worksheet_xml(rows))
    return buffer.getvalue()


def export_projection_run_detailed_xlsx(run: ProjectionRun) -> HttpResponse:
    rows = [[
        "Advisor",
        "Student Name",
        "Student ID",
        "Specialization",
        "Level",
        "Projected Course Code",
        "Projected Course Title",
        "Credits",
        "Source Bucket",
        "Warning Flags",
        "Projection Status",
    ]]
    if run.stale:
        rows.append(
            [
                "WARNING",
                "This projection run is stale.",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "Re-run or review against current snapshot, policy, curriculum, and metadata before operational use.",
                "",
            ]
        )
    for projection in _projection_queryset(run):
        for item in projection.items.filter(included=True, manually_removed=False).select_related("course"):
            rows.append(
                [
                    str(run.advisor),
                    projection.student.student_name,
                    projection.student.student_id,
                    projection.student.specialization or projection.student.program,
                    projection.student.academic_level or projection.student.level,
                    item.course.code,
                    item.course.title,
                    item.credits or item.course.credit_hours,
                    item.source_bucket,
                    ", ".join(item.warning_flags_json or []),
                    projection.status,
                ]
            )
    body = _build_xlsx(sheets=[("Student Projections", rows)])
    response = HttpResponse(body, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="projection_run_{run.pk}_detailed.xlsx"'
    return response


def export_projection_run_aggregated_xlsx(run: ProjectionRun) -> HttpResponse:
    rows = [[
        "Course Code",
        "Course Title",
        "Specialization",
        "Projected Student Count",
        "Status Breakdown",
        "Source Breakdown",
        "Total Credit Demand",
    ]]
    if run.stale:
        rows.append(
            [
                "WARNING",
                "Source data changed after this run was generated.",
                "",
                "",
                "",
                "",
                "Review or regenerate before registrar use.",
            ]
        )
    for row in aggregate_projection_run(run):
        rows.append(
            [
                row["course_code"],
                row["title"],
                row["specialization"],
                row["projected_student_count"],
                json.dumps(row["status_breakdown"], sort_keys=True),
                json.dumps(row["source_breakdown"], sort_keys=True),
                row["total_credit_demand"],
            ]
        )
    body = _build_xlsx(sheets=[("Aggregated Demand", rows)])
    response = HttpResponse(body, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="projection_run_{run.pk}_aggregated.xlsx"'
    return response


@transaction.atomic
def apply_projection_override(*, projection: StudentProjection, actor, course: Course, action: str, override_reason: str = ""):
    if not course.active:
        raise ValueError("Inactive courses cannot be added to or removed from projections.")
    if action == "add":
        requested_code = canonical_projection_course_code(course.code)
        active_codes = {
            canonical_projection_course_code(code)
            for code in projection.items.filter(included=True, manually_removed=False).values_list("course__code", flat=True)
        }
        if requested_code in active_codes:
            raise ValueError("This course, or an equivalent course, is already in the projected next-semester list.")
        item, created = StudentProjectionItem.objects.get_or_create(
            projection=projection,
            course=course,
            defaults={
                "credits": course.credit_hours,
                "source_bucket": StudentProjectionItem.SOURCE_MANUAL,
                "reason_code": REASON_MANUAL_ADVISOR_OVERRIDE,
                "reason_text": "Course added manually by the advisor.",
                "warning_flags_json": [],
                "manually_added": True,
                "included": True,
                "override_reason": override_reason,
                "sort_order": projection.items.count() + 1,
            },
        )
        if not created:
            item.included = True
            item.manually_removed = False
            item.manually_added = True
            item.source_bucket = StudentProjectionItem.SOURCE_MANUAL
            item.reason_code = REASON_MANUAL_ADVISOR_OVERRIDE
            item.reason_text = "Course added manually by the advisor."
            item.override_reason = override_reason
            item.save()
        ProjectionOverrideLog.objects.create(projection=projection, actor=actor, action=ProjectionOverrideLog.ACTION_MANUAL_ADD, course=course, override_reason=override_reason)
    elif action == "remove":
        item = projection.items.filter(course=course, included=True).first()
        if item:
            item.included = False
            item.manually_removed = True
            item.override_reason = override_reason
            item.save(update_fields=["included", "manually_removed", "override_reason", "updated_at"])
        ProjectionOverrideLog.objects.create(projection=projection, actor=actor, action=ProjectionOverrideLog.ACTION_MANUAL_REMOVE, course=course, override_reason=override_reason)
    projection.status = StudentProjection.STATUS_DRAFT
    projection.advisor_review_required = True
    projection.save(update_fields=["status", "advisor_review_required", "updated_at"])
    mark_student_ai_outputs_stale(student=projection.student)


@transaction.atomic
def update_projection_review_status(*, projection: StudentProjection, actor, status: str):
    now = timezone.now()
    projection.status = status
    projection.advisor_review_required = status == StudentProjection.STATUS_DRAFT
    if status == StudentProjection.STATUS_REVIEWED:
        projection.reviewed_at = now
    if status == StudentProjection.STATUS_FINALIZED:
        projection.finalized_at = now
    projection.save(update_fields=["status", "advisor_review_required", "reviewed_at", "finalized_at", "updated_at"])
    if status == StudentProjection.STATUS_REVIEWED:
        action = ProjectionOverrideLog.ACTION_MARK_REVIEWED
    elif status == StudentProjection.STATUS_FINALIZED:
        action = ProjectionOverrideLog.ACTION_MARK_FINALIZED
    else:
        action = ProjectionOverrideLog.ACTION_RESET_REVIEW
    ProjectionOverrideLog.objects.create(
        projection=projection,
        actor=actor,
        action=action,
        metadata_json={"status": status},
    )
    run = projection.run
    total = run.student_projections.count()
    finalized = run.student_projections.filter(status=StudentProjection.STATUS_FINALIZED).count()
    reviewed = run.student_projections.filter(status__in=[StudentProjection.STATUS_REVIEWED, StudentProjection.STATUS_FINALIZED]).count()
    run.ready_for_export = reviewed == total and total > 0
    if finalized == total and total > 0:
        run.status = ProjectionRun.STATUS_FINALIZED
        run.finalized_at = now
    elif run.ready_for_export:
        run.status = ProjectionRun.STATUS_READY
    else:
        run.status = ProjectionRun.STATUS_DRAFT
    run.save(update_fields=["ready_for_export", "status", "finalized_at", "updated_at"])
    mark_student_ai_outputs_stale(student=projection.student)


def latest_projection_run_for_advisor(advisor) -> ProjectionRun | None:
    """
    Latest draft batch owned by ``advisor``.

    Advisors with broad read scope (registrar / superuser) still default to **their own**
    projection runs on the hub — not the newest run in the entire database.
    """
    if not advisor or not getattr(advisor, "is_authenticated", False):
        return None
    return (
        ProjectionRun.objects.filter(advisor=advisor)
        .select_related("policy_version", "settings")
        .order_by("-generated_at", "-id")
        .first()
    )


def get_projection_run_for_advisor(*, user, run_id: int | None = None):
    """
    Resolve a projection run for the advising UI.

    - With ``run_id``: use runs visible to ``user`` (own advisor runs, or all runs if broad scope).
    - Without ``run_id``: use the **requesting user's** latest run as advisor, regardless of broad scope.
    """
    qs = projection_runs_for_user(user).select_related("policy_version", "settings").order_by("-generated_at", "-id")
    if run_id is not None:
        return qs.filter(pk=run_id).first()
    return latest_projection_run_for_advisor(user)
