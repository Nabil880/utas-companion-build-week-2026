"""
Read-only aggregate advising evidence for The Observatory (Phase AI-8B).

No OpenAI calls. No student names, IDs, transcript text, or AI output content.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field

from django.db.models import Count, QuerySet

from apps.advising.models import (
    AdvisingAIJob,
    AdvisingStudentProfile,
    StudentCurrentRegistration,
    StudentRuleEvaluationItem,
    StudentRuleEvaluationRun,
)

ADVISING_BASE_LIMITATIONS: tuple[str, ...] = (
    "advising_aggregate_only_no_student_level_data",
    "advising_ai_content_not_exposed",
    "advising_all_time_no_term_filter",
    "advising_metrics_evidence_signal_not_scored",
    "advising_timetable_optional_for_ojt_or_inactive_cases",
)

AI_TERMINAL_ANALYSIS_STATUSES: frozenset[str] = frozenset({"READY", "NOT_CONFIGURED"})
AI_FAILED_ANALYSIS_STATUSES: frozenset[str] = frozenset({"ERROR"})

_WARN_BLOCK_STATUSES: frozenset[str] = frozenset(
    {
        StudentRuleEvaluationItem.STATUS_WARN,
        StudentRuleEvaluationItem.STATUS_BLOCK,
    }
)

_STUDY_DURATION_WARNING_STATUSES: frozenset[str] = frozenset({"WARNING", "CRITICAL", "EXCEEDED"})


def scoped_advising_profiles(*, course_codes: set[str] | frozenset[str]) -> QuerySet[AdvisingStudentProfile]:
    """
    Advising cohort for Observatory: advisees tied to scoped courses via registration, plus
    transcript-backed profiles for the same advisors (so missing-timetable gaps are visible).
    """
    if not course_codes:
        return AdvisingStudentProfile.objects.none()
    reg_profile_ids = set(
        StudentCurrentRegistration.objects.filter(course_code__in=course_codes)
        .values_list("profile_id", flat=True)
        .distinct()
    )
    advisor_ids = set(
        AdvisingStudentProfile.objects.filter(pk__in=reg_profile_ids)
        .exclude(advisor_id__isnull=True)
        .values_list("advisor_id", flat=True)
    )
    if not advisor_ids and not reg_profile_ids:
        return AdvisingStudentProfile.objects.none()
    qs = AdvisingStudentProfile.objects.filter(latest_transcript_artifact__isnull=False)
    if advisor_ids:
        qs = qs.filter(advisor_id__in=advisor_ids)
    if reg_profile_ids:
        qs = qs | AdvisingStudentProfile.objects.filter(pk__in=reg_profile_ids)
    return qs.distinct()


@dataclass
class AdvisingEvidenceSummary:
    """Cohort-level counts only — safe for Observatory aggregation."""

    total_profiles: int = 0
    profiles_with_transcript: int = 0
    evaluation_completed: int = 0
    ai_analysis_completed: int = 0
    ai_analysis_failed: int = 0
    ai_job_completed_coverage: int = 0
    probation_risk: int = 0
    progression_warning: int = 0
    level_mixing_warning: int = 0
    study_duration_warning: int = 0
    repeat_failure_risk: int = 0
    missing_timetable_evidence: int = 0
    any_academic_risk: int = 0

    def to_public_counts(self) -> dict[str, int]:
        """Serialize counts for tests — no per-student fields."""
        return {k: int(v) for k, v in asdict(self).items()}


def _latest_evaluation_runs(profile_ids: list[int]) -> dict[int, StudentRuleEvaluationRun]:
    latest: dict[int, StudentRuleEvaluationRun] = {}
    if not profile_ids:
        return latest
    for run in (
        StudentRuleEvaluationRun.objects.filter(student_id__in=profile_ids, simulation_mode=False)
        .order_by("student_id", "-evaluated_at", "-id")
        .only("pk", "student_id", "overall_status")
    ):
        if run.student_id not in latest:
            latest[run.student_id] = run
    return latest


def _latest_ai_jobs(profile_ids: list[int]) -> dict[int, AdvisingAIJob]:
    latest: dict[int, AdvisingAIJob] = {}
    if not profile_ids:
        return latest
    for job in (
        AdvisingAIJob.objects.filter(profile_id__in=profile_ids)
        .order_by("profile_id", "-created_at", "-id")
        .only("pk", "profile_id", "status")
    ):
        if job.profile_id not in latest:
            latest[job.profile_id] = job
    return latest


def _items_by_run_id(run_ids: list[int]) -> dict[int, list[StudentRuleEvaluationItem]]:
    grouped: dict[int, list[StudentRuleEvaluationItem]] = defaultdict(list)
    if not run_ids:
        return grouped
    for item in StudentRuleEvaluationItem.objects.filter(run_id__in=run_ids).only(
        "run_id",
        "rule_code",
        "status",
        "data_used",
    ):
        grouped[item.run_id].append(item)
    return grouped


def _registration_profile_ids(profile_ids: list[int]) -> set[int]:
    if not profile_ids:
        return set()
    return set(
        StudentCurrentRegistration.objects.filter(profile_id__in=profile_ids)
        .values("profile_id")
        .annotate(c=Count("id"))
        .filter(c__gt=0)
        .values_list("profile_id", flat=True)
    )


def _item_warn_block(items: list[StudentRuleEvaluationItem], rule_code: str) -> bool:
    for item in items:
        if item.rule_code == rule_code and item.status in _WARN_BLOCK_STATUSES:
            return True
    return False


def _progression_warning(items: list[StudentRuleEvaluationItem], run: StudentRuleEvaluationRun | None) -> bool:
    if run and run.overall_status in {
        StudentRuleEvaluationRun.OVERALL_WARNING,
        StudentRuleEvaluationRun.OVERALL_BLOCKED,
    }:
        return True
    if _item_warn_block(items, "progression_eligibility"):
        return True
    if _item_warn_block(items, "english_requirement"):
        return True
    for item in items:
        if item.rule_code != "progression_eligibility":
            continue
        data = item.data_used if isinstance(item.data_used, dict) else {}
        english_status = str(data.get("english_check_status") or "").upper()
        if english_status in {"MISSING_DATA", "NOT_MET", "BLOCKED"}:
            return True
    return False


def _level_mixing_warning(items: list[StudentRuleEvaluationItem]) -> bool:
    if _item_warn_block(items, "level_mixing"):
        return True
    for item in items:
        if item.rule_code != "level_mixing":
            continue
        data = item.data_used if isinstance(item.data_used, dict) else {}
        mixing_status = str(data.get("level_mixing_status") or "").upper()
        if mixing_status == "NOT_ALLOWED":
            return True
    return False


def _study_duration_warning(items: list[StudentRuleEvaluationItem]) -> bool:
    if _item_warn_block(items, "study_duration"):
        return True
    for item in items:
        if item.rule_code != "study_duration":
            continue
        data = item.data_used if isinstance(item.data_used, dict) else {}
        duration_status = str(data.get("study_duration_status") or "").upper()
        if duration_status in _STUDY_DURATION_WARNING_STATUSES:
            return True
    return False


def _repeat_failure_risk(items: list[StudentRuleEvaluationItem]) -> bool:
    if _item_warn_block(items, "withdrawal_allowance"):
        return True
    for item in items:
        data = item.data_used if isinstance(item.data_used, dict) else {}
        repeated = data.get("repeated_courses") or data.get("failed_courses")
        if isinstance(repeated, list) and len(repeated) > 0:
            return True
        failed_count = data.get("failed_course_count") or data.get("failed_count")
        if isinstance(failed_count, int) and failed_count > 0:
            return True
    return False


def _ai_completed(profile: AdvisingStudentProfile, job: AdvisingAIJob | None) -> bool:
    st = (profile.analysis_status or "").strip().upper()
    if st in AI_TERMINAL_ANALYSIS_STATUSES:
        return True
    if job is not None and job.status == AdvisingAIJob.Status.COMPLETED:
        return True
    return False


def _ai_failed(profile: AdvisingStudentProfile, job: AdvisingAIJob | None) -> bool:
    st = (profile.analysis_status or "").strip().upper()
    if st in AI_FAILED_ANALYSIS_STATUSES:
        return True
    if job is not None and job.status == AdvisingAIJob.Status.FAILED:
        return True
    return False


def build_evidence_summary(profile_qs: QuerySet[AdvisingStudentProfile]) -> AdvisingEvidenceSummary:
    """Aggregate privacy-safe advising signals for a scoped profile queryset."""
    profiles = list(
        profile_qs.only(
            "pk",
            "is_on_probation",
            "analysis_status",
            "latest_transcript_artifact_id",
        )
    )
    summary = AdvisingEvidenceSummary(total_profiles=len(profiles))
    if not profiles:
        return summary

    profile_ids = [p.pk for p in profiles]
    latest_runs = _latest_evaluation_runs(profile_ids)
    latest_jobs = _latest_ai_jobs(profile_ids)
    items_map = _items_by_run_id([r.pk for r in latest_runs.values()])
    with_registration = _registration_profile_ids(profile_ids)

    for profile in profiles:
        has_transcript = bool(profile.latest_transcript_artifact_id)
        if has_transcript:
            summary.profiles_with_transcript += 1

        run = latest_runs.get(profile.pk)
        if run is not None:
            summary.evaluation_completed += 1

        job = latest_jobs.get(profile.pk)
        if _ai_completed(profile, job):
            summary.ai_analysis_completed += 1
        if _ai_failed(profile, job):
            summary.ai_analysis_failed += 1
        if job is not None and job.status == AdvisingAIJob.Status.COMPLETED:
            summary.ai_job_completed_coverage += 1

        items = items_map.get(run.pk, []) if run else []

        probation = bool(profile.is_on_probation) or _item_warn_block(items, "probation_undertaking")
        progression = _progression_warning(items, run)
        level_mix = _level_mixing_warning(items)
        study = _study_duration_warning(items)
        repeat = _repeat_failure_risk(items)

        missing_timetable = has_transcript and profile.pk not in with_registration
        if missing_timetable:
            summary.missing_timetable_evidence += 1

        if probation:
            summary.probation_risk += 1
        if progression:
            summary.progression_warning += 1
        if level_mix:
            summary.level_mixing_warning += 1
        if study:
            summary.study_duration_warning += 1
        if repeat:
            summary.repeat_failure_risk += 1

        if any((probation, progression, level_mix, study, repeat)):
            summary.any_academic_risk += 1

    return summary
