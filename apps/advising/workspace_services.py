from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from django.utils import timezone

from apps.catalog.models import Course

from .course_profile_services import course_advising_profile_service
from .dashboard_services import decorate_student_dashboard
from .evaluation_persistence import (
    evaluate_student_profile,
    get_latest_evaluation_run,
    is_evaluation_stale,
    rerun_student_profile_evaluation,
)
from .evaluation_resolvers import AdvisingContextBuilder, _extract_course_attempts_from_text, _semester_sort_key
from .models import StudentProjection
from .policy_registry import DEFAULT_POLICY_PACK_CODE
from .policy_services import get_active_policy_version
from .projection_services import merged_current_registration_rows_for_profile
from .services import _extract_pdf_text


@dataclass
class TranscriptHistorySection:
    label: str
    rows: list[dict]


def _safe_decimal_text(value):
    if value in ("", None):
        return "—"
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    return str(value)


def _display_level_label(value):
    text = str(value or "").strip()
    if not text:
        return "—"
    return text.replace("_", " ").title()


def _decorate_student(student):
    summary = student.transcript_summary_json or {}
    analysis = student.analysis_json or {}
    student.display_latest_semester = summary.get("latest_semester") or "Latest semester —"
    student.display_gender = summary.get("gender") or "—"
    student.display_birth_date = summary.get("birth_date") or "—"
    student.display_meeting_priority = analysis.get("meeting_priority") or "Review"
    if student.analysis_status in {"PENDING", "RUNNING"}:
        student.display_analysis_summary = "AI advisory insight is running for this advisee."
    elif student.analysis_status == "STALE":
        student.display_analysis_summary = "AI advisory insight needs refresh because the advising data changed."
    elif student.analysis_status == "ERROR":
        student.display_analysis_summary = "AI advisory insight could not be completed for this profile."
    elif student.analysis_status == "NOT_CONFIGURED":
        student.display_analysis_summary = "AI advisory insight is not configured yet for this environment."
    else:
        student.display_analysis_summary = analysis.get("insight_summary") or analysis.get("summary") or "AI advisory insight is not available yet."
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


def _decorate_evaluation(student):
    run = get_latest_evaluation_run(student=student)
    if is_evaluation_stale(student=student):
        run, _ = evaluate_student_profile(student=student, persist=True)
    elif run is None:
        run, _ = evaluate_student_profile(student=student, persist=True)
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


def _progression_workspace_summary(student):
    progression = next((item for item in getattr(student, "display_evaluation_items", []) if item.rule_code == "progression_eligibility"), None)
    english = next((item for item in getattr(student, "display_evaluation_items", []) if item.rule_code == "english_requirement"), None)
    if not progression:
        return {
            "intake": student.display_intake_regime_label or "—",
            "current_level": student.display_academic_level,
            "target_level": "—",
            "rule_used": "—",
            "credits_check": "Pending",
            "gpa_check": "Pending",
            "english_check": student.display_english_status if hasattr(student, "display_english_status") else "Pending",
            "final_result": "Pending",
            "reasoning": "No persisted progression evaluation is available yet.",
        }

    data = progression.data_used or {}
    english_data = english.data_used or {}
    check_map = {
        "MET": "Met",
        "NOT_MET": "Not met",
        "MISSING_DATA": "Pending",
        "NOT_APPLICABLE": "Not applicable",
    }
    english_check_workspace = {
        "MET": "Met",
        "NOT_MET": "Attention needed",
        "MISSING_DATA": "Pending",
        "NOT_APPLICABLE": "Not applicable",
    }
    return {
        "intake": student.display_intake_regime_label or "—",
        "current_level": _display_level_label(data.get("current_level") or student.display_academic_level),
        "target_level": _display_level_label(data.get("target_level")),
        "rule_used": data.get("rule_scope_label") or progression.source_rule_reference or "—",
        "credits_check": check_map.get(data.get("credit_check_status"), "Pending"),
        "gpa_check": check_map.get(data.get("gpa_check_status"), "Pending"),
        "english_check": english_data.get("english_display") or english_check_workspace.get(data.get("english_check_status"), "Pending"),
        "final_result": data.get("progression_display") or student.display_progression_status,
        "reasoning": data.get("reasoning_text") or progression.detailed_reason or progression.short_reason,
    }


def _level_mixing_workspace_summary(student):
    level_mixing = next((item for item in getattr(student, "display_evaluation_items", []) if item.rule_code == "level_mixing"), None)
    if not level_mixing:
        return {
            "current_level": student.display_academic_level,
            "target_level": "—",
            "final_result": getattr(student, "display_level_mixing_status", "Pending"),
            "reasoning": "No persisted level mixing evaluation is available yet.",
        }

    data = level_mixing.data_used or {}
    return {
        "current_level": _display_level_label(data.get("current_level") or student.display_academic_level),
        "target_level": _display_level_label(data.get("target_level")),
        "final_result": data.get("level_mixing_display") or getattr(student, "display_level_mixing_status", "Pending"),
        "reasoning": data.get("reasoning_text") or level_mixing.detailed_reason or level_mixing.short_reason,
    }


def _study_duration_workspace_summary(student):
    study_duration = next((item for item in getattr(student, "display_evaluation_items", []) if item.rule_code == "study_duration"), None)
    if not study_duration:
        return {
            "current_level": student.display_academic_level,
            "start_term": student.dept_entry_term_label or student.intake_semester or "—",
            "current_term": student.current_semester_label or "—",
            "regular_semesters_used": getattr(student, "display_regular_semesters_used", "—"),
            "regular_semesters_remaining": getattr(student, "display_regular_semesters_remaining", "—"),
            "final_result": getattr(student, "display_study_duration_status", "Pending"),
            "reasoning": getattr(student, "display_study_duration_reasoning", "") or "No persisted study duration evaluation is available yet.",
        }

    data = study_duration.data_used or {}
    return {
        "current_level": _display_level_label(data.get("current_level") or student.display_academic_level),
        "start_term": data.get("start_term") or student.dept_entry_term_label or student.intake_semester or "—",
        "current_term": data.get("current_term") or student.current_semester_label or "—",
        "regular_semesters_used": data.get("regular_semesters_used", getattr(student, "display_regular_semesters_used", "—")),
        "regular_semesters_remaining": data.get("regular_semesters_remaining", getattr(student, "display_regular_semesters_remaining", "—")),
        "final_result": data.get("study_duration_display") or getattr(student, "display_study_duration_status", "Pending"),
        "reasoning": data.get("study_duration_reasoning") or study_duration.detailed_reason or study_duration.short_reason,
    }


def _repeat_to_improve_workspace_summary(student):
    repeat_item = next((item for item in getattr(student, "display_evaluation_items", []) if item.rule_code == "repeat_to_improve"), None)
    bool_display = {True: "Yes", False: "No", None: "—"}
    if not repeat_item:
        return {
            "final_result": getattr(student, "display_repeat_to_improve_status", "Pending"),
            "repeat_allowed": "—",
            "approval_required": "—",
            "undertaking_required": "—",
            "repeated_passed_withdrawal_blocked": "—",
            "reasoning": getattr(student, "display_repeat_to_improve_reasoning", "") or "No persisted repeat-to-improve evaluation is available yet.",
        }

    data = repeat_item.data_used or {}
    return {
        "final_result": data.get("repeat_to_improve_display") or getattr(student, "display_repeat_to_improve_status", "Pending"),
        "repeat_allowed": bool_display.get(data.get("repeat_allowed")),
        "approval_required": bool_display.get(data.get("approval_required")),
        "undertaking_required": bool_display.get(data.get("undertaking_required")),
        "repeated_passed_withdrawal_blocked": bool_display.get(data.get("repeated_passed_course_withdrawal_blocked")),
        "reasoning": data.get("reasoning_text") or repeat_item.detailed_reason or repeat_item.short_reason,
    }


def _withdrawal_workspace_summary(student):
    withdrawal = next((item for item in getattr(student, "display_evaluation_items", []) if item.rule_code == "withdrawal_allowance"), None)
    if not withdrawal:
        return {
            "final_result": getattr(student, "display_withdrawal_status", "Pending"),
            "scope": "—",
            "maximum_allowed": "—",
            "used": "—",
            "remaining": "—",
            "deadline": getattr(student, "display_withdrawal_deadline", "") or "—",
            "mixed_level_restriction": "Pending",
            "reasoning": getattr(student, "display_withdrawal_reasoning", "") or "No persisted withdrawal evaluation is available yet.",
        }

    data = withdrawal.data_used or {}
    restriction_map = {
        "BLOCKED": "Blocked",
        "CONFIGURED": "Configured",
        "NOT_APPLICABLE": "Not applicable",
        "PENDING": "Pending",
    }
    return {
        "final_result": data.get("withdrawal_display") or getattr(student, "display_withdrawal_status", "Pending"),
        "scope": data.get("applicable_withdrawal_scope") or "—",
        "maximum_allowed": data.get("maximum_withdrawals_allowed", "—"),
        "used": data.get("withdrawals_used", "—"),
        "remaining": data.get("withdrawals_remaining", "—"),
        "deadline": data.get("deadline_applicability") or getattr(student, "display_withdrawal_deadline", "") or "—",
        "mixed_level_restriction": restriction_map.get(data.get("mixed_level_restriction_status"), "Pending"),
        "reasoning": data.get("reasoning_text") or withdrawal.detailed_reason or withdrawal.short_reason,
    }


def _probation_workspace_summary(student):
    probation = next((item for item in getattr(student, "display_evaluation_items", []) if item.rule_code == "probation_undertaking"), None)
    bool_display = {True: "Yes", False: "No", None: "—"}
    if not probation:
        return {
            "final_result": getattr(student, "display_probation_status", "Pending"),
            "undertaking_required": "—",
            "special_follow_up_required": "—",
            "monitoring_body": "—",
            "advisory_severity": "—",
            "reasoning": getattr(student, "display_probation_reasoning", "") or "No persisted probation evaluation is available yet.",
        }

    data = probation.data_used or {}
    body_map = {
        "student_progression_committee": "Student Progression Committee",
        "advisor_only": "Advisor only",
        "registrar_only": "Registrar only",
        "mixed": "Mixed",
    }
    return {
        "final_result": data.get("probation_display") or getattr(student, "display_probation_status", "Pending"),
        "undertaking_required": bool_display.get(data.get("undertaking_required")),
        "special_follow_up_required": bool_display.get(data.get("special_follow_up_required")),
        "monitoring_body": body_map.get(data.get("monitoring_body"), data.get("monitoring_body") or "—"),
        "advisory_severity": str(data.get("advisory_severity") or "—").replace("_", " ").title(),
        "reasoning": data.get("reasoning_text") or probation.detailed_reason or probation.short_reason,
    }


def _postponement_workspace_summary(student):
    postponement = next((item for item in getattr(student, "display_evaluation_items", []) if item.rule_code == "postponement_allowance"), None)
    bool_display = {True: "Yes", False: "No", None: "—"}
    approval_body_map = {
        "branch_council": "Branch Council",
        "registrar": "Registrar",
        "advisor": "Advisor",
        "mixed": "Mixed",
    }
    if not postponement:
        return {
            "final_result": getattr(student, "display_postponement_status", "Pending"),
            "limit": getattr(student, "display_postponement_limit", "—") or "—",
            "used": getattr(student, "display_postponement_used", "—"),
            "remaining": getattr(student, "display_postponement_remaining", "—"),
            "deadline": getattr(student, "display_postponement_deadline", "—") or "—",
            "exception_route": bool_display.get(getattr(student, "display_postponement_exception", None)),
            "approval_body": "—",
            "counts_toward_study_duration": "—",
            "status_update_required": "—",
            "allowance_paid": "—",
            "reasoning": getattr(student, "display_postponement_reasoning", "") or "No persisted postponement evaluation is available yet.",
        }

    data = postponement.data_used or {}
    return {
        "final_result": data.get("postponement_display") or getattr(student, "display_postponement_status", "Pending"),
        "limit": data.get("maximum_standard_postponements", "—"),
        "used": data.get("postponements_used", "—"),
        "remaining": data.get("postponements_remaining", "—"),
        "deadline": data.get("deadline_applicability") or getattr(student, "display_postponement_deadline", "") or "—",
        "exception_route": bool_display.get(data.get("exceptional_third_postponement_allowed")),
        "approval_body": approval_body_map.get(data.get("exceptional_approval_body"), data.get("exceptional_approval_body") or "—"),
        "counts_toward_study_duration": bool_display.get(data.get("counts_toward_study_duration")),
        "status_update_required": bool_display.get(data.get("next_semester_status_update_required")),
        "allowance_paid": bool_display.get(data.get("allowance_paid_during_postponement")),
        "reasoning": data.get("reasoning_text") or postponement.detailed_reason or postponement.short_reason,
    }


def _prerequisite_coreg_workspace_summary(student):
    prerequisite = next((item for item in getattr(student, "display_evaluation_items", []) if item.rule_code == "prerequisite_coreg"), None)
    if not prerequisite:
        return {
            "final_result": getattr(student, "display_prerequisite_coreg_status", "Pending"),
            "issue_count": getattr(student, "display_prerequisite_issue_count", 0),
            "same_semester_exceptions": getattr(student, "display_prerequisite_same_semester_exception", 0),
            "pairing_issues": getattr(student, "display_prerequisite_pairing_issue", 0),
            "reasoning": getattr(student, "display_prerequisite_reasoning", "") or "Awaiting candidate course selection.",
        }

    data = prerequisite.data_used or {}
    return {
        "final_result": data.get("prerequisite_coreg_display") or getattr(student, "display_prerequisite_coreg_status", "Pending"),
        "issue_count": data.get("issue_count", 0),
        "same_semester_exceptions": data.get("same_semester_exception_count", 0),
        "pairing_issues": data.get("pairing_issue_count", 0),
        "reasoning": data.get("reasoning_text") or prerequisite.detailed_reason or prerequisite.short_reason,
    }


def _course_badges(item):
    badges = []
    if item.get("withdrawn"):
        badges.append("Withdrawn")
    if item.get("failed"):
        badges.append("Failed")
    if item.get("repeat"):
        badges.append("Repeated")
    if item.get("risk"):
        badges.append("Current risk")
    if item.get("passed") and not badges:
        badges.append("Passed")
    return badges


def _extract_attempt_history(student):
    transcript_text = ""
    artifact = student.latest_transcript_artifact
    if artifact and artifact.file:
        artifact.file.open("rb")
        try:
            transcript_text = _extract_pdf_text(artifact.file.read())
        except Exception:
            transcript_text = ""
        finally:
            artifact.file.close()
    if not transcript_text:
        return [], {}

    attempts = _extract_course_attempts_from_text(transcript_text)
    course_codes = sorted({attempt.course_code for attempt in attempts if attempt.course_code})
    courses = list(Course.objects.filter(code__in=course_codes).order_by("code"))
    profile_map = course_advising_profile_service.get_bulk_course_profiles(courses)
    by_code = defaultdict(list)
    for attempt in attempts:
        by_code[attempt.course_code].append(attempt)

    grouped = defaultdict(list)
    quick_filters = {
        "all": [],
        "failed": [],
        "withdrawn": [],
        "repeated": [],
        "passed": [],
        "risk": [],
    }
    for attempt in attempts:
        repeated = len(by_code[attempt.course_code]) > 1
        risk = attempt.failed or attempt.withdrawn or attempt.grade in {"D", "D+", "C-"}
        row = {
            "course_code": attempt.course_code,
            "course_title": attempt.course_title,
            "grade": attempt.grade or "—",
            "status": attempt.result_status or "—",
            "credit_hours": _safe_decimal_text(attempt.credit_hours) if attempt.credit_hours is not None else "—",
            "semester_label": attempt.semester_label or "Unknown semester",
            "repeat": repeated,
            "withdrawn": attempt.withdrawn,
            "failed": attempt.failed,
            "passed": attempt.passed,
            "risk": risk,
            "badges": [],
            "course_profile": profile_map.get(attempt.course_code, {}),
        }
        row["badges"] = _course_badges(row)
        grouped[row["semester_label"]].append(row)
        quick_filters["all"].append(row)
        if attempt.failed:
            quick_filters["failed"].append(row)
        if attempt.withdrawn:
            quick_filters["withdrawn"].append(row)
        if repeated:
            quick_filters["repeated"].append(row)
        if attempt.passed:
            quick_filters["passed"].append(row)
        if risk:
            quick_filters["risk"].append(row)

    sections = [
        TranscriptHistorySection(label=label, rows=grouped[label])
        for label in sorted(grouped.keys(), key=_semester_sort_key, reverse=True)
    ]
    return sections, quick_filters


def _curriculum_snapshot(student):
    builder = AdvisingContextBuilder()
    context = builder.build(student=student)
    if not context.curriculum_plan:
        return {
            "plan": None,
            "current_courses": [],
            "completed_courses": [],
            "outstanding_courses": [],
            "next_level": context.next_level_key or "—",
        }

    from apps.advising.course_equivalencies import canonicalize_advising_course_code

    passed_codes = {code for code, attempt in context.latest_attempt_by_course.items() if attempt.passed}
    catalog_courses = [pc.course for pc in context.curriculum_courses if pc.course_id]
    curriculum_profile_map = course_advising_profile_service.get_bulk_course_profiles(catalog_courses)
    current_level_courses = []
    completed_courses = []
    outstanding_courses = []
    current_level_key = context.current_level_key

    for plan_course in context.curriculum_courses:
        code = plan_course.entry_code
        canon = canonicalize_advising_course_code(code)
        course_info = {
            "code": code,
            "title": plan_course.entry_title,
            "recommended_semester": plan_course.recommended_semester or "—",
            "requirement_type": plan_course.get_requirement_type_display(),
            "completed": canon in passed_codes,
            "course_profile": curriculum_profile_map.get(code, {}) if plan_course.course_id else {},
            "plan_only": not plan_course.course_id,
        }
        if current_level_key in plan_course.level_bucket.upper().replace("-", "_"):
            current_level_courses.append(course_info)
        if course_info["completed"]:
            completed_courses.append(course_info)
        elif plan_course.active:
            outstanding_courses.append(course_info)

    return {
        "plan": context.curriculum_plan,
        "current_courses": current_level_courses,
        "completed_courses": completed_courses,
        "outstanding_courses": outstanding_courses,
        "next_level": context.next_level_key or "—",
    }


def _simulation_overrides(student, cleaned_data):
    overrides = {}
    failed_count = cleaned_data.get("simulate_failed_courses")
    if failed_count == "1":
        current = Decimal(str(student.cumulative_gpa or "0"))
        overrides["cumulative_gpa"] = max(Decimal("0.00"), current - Decimal("0.25"))
        overrides["level_gpa"] = max(Decimal("0.00"), Decimal(str(student.level_gpa or current or "0")) - Decimal("0.25"))
    elif failed_count == "2":
        current = Decimal(str(student.cumulative_gpa or "0"))
        overrides["cumulative_gpa"] = max(Decimal("0.00"), current - Decimal("0.50"))
        overrides["level_gpa"] = max(Decimal("0.00"), Decimal(str(student.level_gpa or current or "0")) - Decimal("0.50"))
        overrides["is_on_probation"] = True
        overrides["probation_status"] = "Probation"

    if cleaned_data.get("simulate_english_met"):
        policy_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        threshold = Decimal("5.0")
        if policy_version:
            english_rule = policy_version.rule_values.filter(rule_definition__group__code="english_progression").order_by("display_order", "id").first()
            if english_rule:
                minimum = english_rule.json_value.get("minimum_ielts_score")
                if minimum not in ("", None):
                    threshold = Decimal(str(minimum))
        overrides["ielts_score"] = threshold

    repeat_course = (cleaned_data.get("simulate_repeat_course_passed") or "").strip().upper()
    if repeat_course:
        overrides["override_attempts"] = [
            {
                "course_code": repeat_course,
                "grade": "B",
                "result_status": "PASS",
                "passed": True,
                "failed": False,
                "withdrawn": False,
                "semester_label": student.current_semester_label or "Simulated Semester",
            }
        ]

    target_codes = [
        code.strip().upper()
        for code in (cleaned_data.get("target_course_codes") or "").replace("\n", ",").split(",")
        if code.strip()
    ]
    if target_codes:
        overrides["target_course_codes"] = target_codes
    return overrides


def _projection_registration_block(student):
    if not student.advisor_id:
        return None
    projection = (
        StudentProjection.objects.filter(student=student, run__advisor_id=student.advisor_id)
        .select_related("run")
        .order_by("-run__generated_at")
        .first()
    )
    if not projection:
        return None
    payload = projection.engine_payload_json or {}
    deferred_n = len(payload.get("deferred_courses") or [])
    return {
        "target_term": projection.run.target_term,
        "run_id": projection.run_id,
        "recommendation_status": projection.recommendation_status or "—",
        "reasoning": (projection.recommendation_reasoning or projection.summary_text or "").strip(),
        "predicted_count": projection.items.filter(included=True, manually_removed=False).count(),
        "blocked_count": projection.exclusions.count(),
        "deferred_count": deferred_n,
        "rule_warning_count": len(projection.rule_flags_json or []),
        "run_stale": projection.run.stale,
    }


def get_student_workspace(*, student, simulation_form=None, force_rerun=False):
    _decorate_student(student)
    if force_rerun:
        rerun_student_profile_evaluation(student=student)
    _decorate_evaluation(student)
    decorate_student_dashboard(student)
    progression_summary = _progression_workspace_summary(student)
    level_mixing_summary = _level_mixing_workspace_summary(student)
    study_duration_summary = _study_duration_workspace_summary(student)
    repeat_to_improve_summary = _repeat_to_improve_workspace_summary(student)
    withdrawal_summary = _withdrawal_workspace_summary(student)
    probation_summary = _probation_workspace_summary(student)
    postponement_summary = _postponement_workspace_summary(student)
    prerequisite_coreg_summary = _prerequisite_coreg_workspace_summary(student)

    latest_run = get_latest_evaluation_run(student=student)
    transcript_sections, transcript_filters = _extract_attempt_history(student)
    curriculum = _curriculum_snapshot(student)

    simulation_result = None
    if simulation_form is not None and simulation_form.is_valid():
        overrides = _simulation_overrides(student, simulation_form.cleaned_data)
        if overrides:
            _, simulation = evaluate_student_profile(student=student, persist=False, simulation_overrides=overrides)
            simulation_result = simulation

    active_policy_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
    policy_warning = None if active_policy_version else "No active published policy version is available for deterministic advising."
    curriculum_warning = None if curriculum["plan"] else f"No active curriculum map is configured for {student.display_specialization}."
    evaluation_warning = None
    if not latest_run:
        evaluation_warning = "No persisted deterministic evaluation exists yet for this advisee."
    elif is_evaluation_stale(student=student):
        evaluation_warning = "The stored deterministic evaluation is stale and should be re-run."

    return {
        "student": student,
        "latest_run": latest_run,
        "policy_version": active_policy_version,
        "policy_warning": policy_warning,
        "curriculum": curriculum,
        "curriculum_warning": curriculum_warning,
        "evaluation_warning": evaluation_warning,
        "transcript_sections": transcript_sections,
        "transcript_filters": transcript_filters,
        "simulation_result": simulation_result,
        "generated_at": timezone.localtime(timezone.now()),
        "progression_summary": progression_summary,
        "level_mixing_summary": level_mixing_summary,
        "study_duration_summary": study_duration_summary,
        "repeat_to_improve_summary": repeat_to_improve_summary,
        "withdrawal_summary": withdrawal_summary,
        "probation_summary": probation_summary,
        "postponement_summary": postponement_summary,
        "prerequisite_coreg_summary": prerequisite_coreg_summary,
        "projected_registration": _projection_registration_block(student),
        "current_registrations": merged_current_registration_rows_for_profile(student),
    }
