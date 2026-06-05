from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from django.utils import timezone


def _decimal_or_none(value):
    if value in ("", None):
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _parse_iso(value: str):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return timezone.localtime(parsed)


def _format_timestamp(dt):
    if not dt:
        return ""
    return dt.strftime("%d %b %Y, %I:%M %p").replace(", 0", ", ")


def _safe_str(value):
    return str(value or "").strip()


def _find_rule_item(student, rule_code: str):
    for item in getattr(student, "display_evaluation_items", []) or []:
        if item.rule_code == rule_code:
            return item
    return None


def _progression_display(student):
    progression = _find_rule_item(student, "progression_eligibility")
    if not progression:
        return "Pending"
    return progression.data_used.get("progression_display") or {
        "PASS": "Eligible",
        "BLOCK": "Not eligible",
        "UNKNOWN": "Pending",
        "WARN": "Pending",
        "INFO": "No rule",
    }.get(progression.status, "Pending")


def _english_display(student):
    english = _find_rule_item(student, "english_requirement")
    if not english:
        return "Pending"
    return english.data_used.get("english_display") or {
        "PASS": "Satisfied",
        "BLOCK": "Attention needed",
        "UNKNOWN": "Pending",
        "WARN": "Review advised",
        "INFO": "Pending",
    }.get(english.status, "Pending")


def _level_mixing_display(student):
    level_mixing = _find_rule_item(student, "level_mixing")
    if not level_mixing:
        return "Pending"
    return level_mixing.data_used.get("level_mixing_display") or {
        "PASS": "Allowed",
        "BLOCK": "Not allowed",
        "UNKNOWN": "Pending",
        "WARN": "Pending",
        "INFO": "No rule",
    }.get(level_mixing.status, "Pending")


def _study_duration_display(student):
    duration = _find_rule_item(student, "study_duration")
    if not duration:
        return "Pending"
    return duration.data_used.get("study_duration_display") or {
        "PASS": "Normal",
        "WARN": "Warning",
        "BLOCK": "Critical",
        "UNKNOWN": "Pending",
        "INFO": "No rule",
    }.get(duration.status, "Pending")


def _repeat_to_improve_display(student):
    repeat_item = _find_rule_item(student, "repeat_to_improve")
    if not repeat_item:
        return "Pending"
    return repeat_item.data_used.get("repeat_to_improve_display") or {
        "BLOCK": "Not allowed",
        "UNKNOWN": "Pending",
        "INFO": "No rule",
    }.get(repeat_item.status, "Pending")


def _withdrawal_display(student):
    withdrawal = _find_rule_item(student, "withdrawal_allowance")
    if not withdrawal:
        return "Pending"
    return withdrawal.data_used.get("withdrawal_display") or {
        "PASS": "Allowed",
        "WARN": "Limited",
        "BLOCK": "Not allowed",
        "UNKNOWN": "Pending",
        "INFO": "No rule",
    }.get(withdrawal.status, "Pending")


def _probation_display(student):
    probation_item = _find_rule_item(student, "probation_undertaking")
    if not probation_item:
        return "Pending"
    return probation_item.data_used.get("probation_display") or {
        "WARN": "On probation",
        "UNKNOWN": "Pending",
        "INFO": "Clear",
        "BLOCK": "On probation",
        "PASS": "Clear",
    }.get(probation_item.status, "Pending")


def _postponement_display(student):
    postponement = _find_rule_item(student, "postponement_allowance")
    if not postponement:
        return "Pending"
    return postponement.data_used.get("postponement_display") or {
        "PASS": "Allowed",
        "WARN": "Exception route",
        "BLOCK": "Not allowed",
        "UNKNOWN": "Pending",
        "INFO": "No rule",
    }.get(postponement.status, "Pending")


def _prerequisite_coreg_display(student):
    prereq = _find_rule_item(student, "prerequisite_coreg")
    if not prereq:
        return "Pending"
    return prereq.data_used.get("prerequisite_coreg_display") or {
        "PASS": "Valid",
        "WARN": "Warning",
        "BLOCK": "Blocked",
        "UNKNOWN": "Pending",
        "INFO": "No rule",
    }.get(prereq.status, "Pending")


def _evaluation_has_warning(student) -> bool:
    return any(
        item.status in {"WARN", "UNKNOWN"} or item.needs_registrar_review
        for item in getattr(student, "display_evaluation_items", []) or []
    )


def _has_advisee_report_match(student) -> bool:
    freshness = student.source_freshness_json or {}
    if freshness.get("advisee_report_imported_at") or freshness.get("advisee_report_refreshed_at"):
        return True
    if (
        student.intake_classification_basis == "DEPT_SEM_THRESHOLD"
        and (student.intake_semester or student.dept_entry_term_label)
    ):
        return True
    summary_fields = [
        student.utas_email,
        student.mobile_number,
        student.intake_semester,
        student.total_advised_current_sem,
        student.total_registered_current_sem,
        student.eligibility_status,
        student.fdl4_score,
        student.ielts_score,
    ]
    return any(value not in ("", None) for value in summary_fields)


def _freshness_details(student):
    freshness = student.source_freshness_json or {}
    transcript_dt = _parse_iso(
        freshness.get("transcript_refreshed_at") or freshness.get("transcript_imported_at")
    )
    advisee_dt = _parse_iso(
        freshness.get("advisee_report_refreshed_at") or freshness.get("advisee_report_imported_at")
    )
    latest_dt = max([dt for dt in [transcript_dt, advisee_dt] if dt], default=None)
    if advisee_dt and transcript_dt:
        label = f"Updated {_format_timestamp(latest_dt)}"
        state = "fresh"
    elif transcript_dt:
        label = f"Transcript only · {_format_timestamp(transcript_dt)}"
        state = "partial"
    else:
        label = "Awaiting imports"
        state = "stale"
    return {
        "label": label,
        "state": state,
        "latest_at": latest_dt,
        "has_advisee_report": bool(advisee_dt),
    }


def attach_evaluation_run_for_dashboard(student, evaluation_run):
    """
    Populate rule-item displays from a specific persisted evaluation run (e.g. the snapshot
    stored on ``StudentProjection``), instead of the latest global evaluation.
    """
    from django.utils import timezone

    from apps.advising.evaluation_persistence import is_evaluation_stale

    if not evaluation_run:
        student.display_overall_advising_status = getattr(student, "display_overall_advising_status", "") or "NEEDS_REVIEW"
        student.display_evaluation_items = []
        student.display_top_issues = []
        student.display_top_recommendations = []
        student.display_evaluation_generated_at = ""
        student.display_evaluation_is_stale = True
        return student
    student.display_overall_advising_status = evaluation_run.overall_status
    student.display_top_issues = evaluation_run.top_issues
    student.display_top_recommendations = evaluation_run.top_recommendations
    student.display_evaluation_items = list(evaluation_run.items.all())
    student.display_evaluation_generated_at = timezone.localtime(evaluation_run.evaluated_at).strftime("%d %b %Y, %I:%M %p").replace(", 0", ", ")
    student.display_evaluation_is_stale = is_evaluation_stale(student=student)
    return student


def decorate_student_dashboard(student):
    progression = _find_rule_item(student, "progression_eligibility")
    english = _find_rule_item(student, "english_requirement")
    undertaking = _find_rule_item(student, "probation_undertaking")
    duration = _find_rule_item(student, "study_duration")
    probation_text = _safe_str(student.probation_status or student.probation_label)
    cgpa = _decimal_or_none(student.cumulative_gpa)
    sem_gpa = _decimal_or_none(student.semester_gpa)
    level_gpa = _decimal_or_none(student.level_gpa)
    has_advisee_report = _has_advisee_report_match(student)
    missing_eligibility_data = not _safe_str(student.eligibility_status)
    missing_english_data = english is not None and english.status == "UNKNOWN"
    gpa_at_risk = (cgpa is not None and cgpa < Decimal("2.0")) or (sem_gpa is not None and sem_gpa < Decimal("2.0"))
    on_probation_flag = bool(student.is_on_probation) or (
        bool(probation_text)
        and "probation" in probation_text.lower()
        and not any(
            phrase in probation_text.lower()
            for phrase in ("not on probation", "no probation", "clear of probation", "not on academic probation")
        )
    )
    at_risk_only = bool(gpa_at_risk and not on_probation_flag)
    at_risk = bool(on_probation_flag) or gpa_at_risk
    unresolved_warnings = _evaluation_has_warning(student)
    progression_ready = progression is not None and progression.status == "PASS"
    english_attention = english is not None and english.status in {"BLOCK", "WARN"}
    gpa_blocked = progression is not None and progression.status == "BLOCK" and "gpa" in f"{progression.short_reason} {progression.detailed_reason}".lower()
    undertaking_payload = undertaking.data_used if undertaking else {}
    undertaking_required = undertaking_payload.get("undertaking_required") is True
    time_critical = duration is not None and (duration.status in {"WARN", "BLOCK"} or duration.severity == "critical")
    needs_projection_review = any(
        [
            not has_advisee_report,
            missing_eligibility_data,
            unresolved_warnings,
            getattr(student, "display_overall_advising_status", "") in {"BLOCKED", "WARNING", "NEEDS_REVIEW"},
        ]
    )

    badges = []
    if progression_ready:
        badges.append({"label": "Eligible for next level", "tone": "success"})
    if gpa_blocked:
        badges.append({"label": "Blocked by GPA", "tone": "danger"})
    if english_attention:
        badges.append({"label": "English advisory", "tone": "warning"})
    if on_probation_flag:
        badges.append({"label": "Probation", "tone": "warning"})
    elif at_risk_only:
        badges.append({"label": "At risk", "tone": "warning"})
    if undertaking_required:
        badges.append({"label": "Undertaking required", "tone": "warning"})
    if unresolved_warnings:
        badges.append({"label": "Rule warnings", "tone": "neutral"})
    if needs_projection_review:
        badges.append({"label": "Projection pending", "tone": "neutral"})
    if time_critical:
        badges.append({"label": "Time critical", "tone": "danger"})

    freshness = _freshness_details(student)
    student.display_specialization = _safe_str(student.specialization or student.program) or "—"
    student.display_academic_level = _safe_str(student.academic_level or student.level) or "—"
    student.display_status_code = _safe_str(student.status_code) or "—"
    student.display_eligibility_status = _safe_str(student.eligibility_status) or "Missing"
    student.display_probation_status = probation_text or "—"
    student.display_level_gpa = level_gpa
    student.display_level_gpa_text = f"{level_gpa:.2f}" if level_gpa is not None else "—"
    student.display_cgpa_text = f"{cgpa:.2f}" if cgpa is not None else "—"
    student.display_intake_regime_label = "Old" if student.intake_regime == "OLD" else "New" if student.intake_regime == "NEW" else ""
    student.display_progression_status = _progression_display(student)
    student.display_english_status = _english_display(student)
    student.display_level_mixing_status = _level_mixing_display(student)
    student.display_study_duration_status = _study_duration_display(student)
    student.display_repeat_to_improve_status = _repeat_to_improve_display(student)
    student.display_withdrawal_status = _withdrawal_display(student)
    student.display_probation_status = _probation_display(student) if _find_rule_item(student, "probation_undertaking") else probation_text or "—"
    repeat_item = _find_rule_item(student, "repeat_to_improve")
    repeat_data = repeat_item.data_used if repeat_item else {}
    student.display_repeat_to_improve_reasoning = repeat_data.get("reasoning_text") or ""
    withdrawal = _find_rule_item(student, "withdrawal_allowance")
    withdrawal_data = withdrawal.data_used if withdrawal else {}
    student.display_withdrawal_used = withdrawal_data.get("withdrawals_used")
    student.display_withdrawal_remaining = withdrawal_data.get("withdrawals_remaining")
    student.display_withdrawal_deadline = withdrawal_data.get("withdrawal_deadline_display") or ""
    student.display_withdrawal_reasoning = withdrawal_data.get("reasoning_text") or ""
    probation_item = _find_rule_item(student, "probation_undertaking")
    probation_data = probation_item.data_used if probation_item else {}
    student.display_probation_reasoning = probation_data.get("reasoning_text") or ""
    student.display_probation_monitoring_body = probation_data.get("monitoring_body") or ""
    student.display_probation_undertaking_required = probation_data.get("undertaking_required")
    student.display_probation_follow_up_required = probation_data.get("special_follow_up_required")
    student.display_probation_severity = probation_data.get("advisory_severity") or ""
    postponement = _find_rule_item(student, "postponement_allowance")
    postponement_data = postponement.data_used if postponement else {}
    student.display_postponement_status = _postponement_display(student)
    student.display_postponement_reasoning = postponement_data.get("reasoning_text") or ""
    student.display_postponement_limit = postponement_data.get("maximum_standard_postponements")
    student.display_postponement_used = postponement_data.get("postponements_used")
    student.display_postponement_remaining = postponement_data.get("postponements_remaining")
    student.display_postponement_deadline = postponement_data.get("postponement_deadline_display") or ""
    student.display_postponement_exception = postponement_data.get("exceptional_third_postponement_allowed")
    prereq = _find_rule_item(student, "prerequisite_coreg")
    prereq_data = prereq.data_used if prereq else {}
    student.display_prerequisite_coreg_status = _prerequisite_coreg_display(student)
    student.display_prerequisite_issue_count = prereq_data.get("issue_count", 0)
    student.display_prerequisite_same_semester_exception = prereq_data.get("same_semester_exception_count", 0)
    student.display_prerequisite_pairing_issue = prereq_data.get("pairing_issue_count", 0)
    student.display_prerequisite_reasoning = prereq_data.get("reasoning_text") or ""
    duration = _find_rule_item(student, "study_duration")
    duration_data = duration.data_used if duration else {}
    student.display_regular_semesters_used = duration_data.get("regular_semesters_used")
    student.display_regular_semesters_remaining = duration_data.get("regular_semesters_remaining")
    student.display_study_duration_reasoning = duration_data.get("study_duration_reasoning") or ""
    student.display_fdl4_text = f"FDL4 {student.fdl4_score}" if student.fdl4_score is not None else ""
    student.display_ielts_text = f"IELTS {student.ielts_score}" if student.ielts_score is not None else ""
    student.display_freshness_label = freshness["label"]
    student.display_freshness_state = freshness["state"]
    student.dashboard_badges = badges
    student.dashboard_badges_preview = badges[:4]
    student.dashboard_has_advisee_report = has_advisee_report
    student.dashboard_missing_eligibility = missing_eligibility_data
    student.dashboard_missing_english = missing_english_data
    student.dashboard_at_risk = at_risk
    student.dashboard_unresolved_warnings = unresolved_warnings
    student.dashboard_progression_ready = progression_ready
    student.dashboard_english_attention = english_attention
    student.dashboard_needs_projection_review = needs_projection_review
    student.dashboard_overall_status = _safe_str(getattr(student, "display_overall_advising_status", "")) or "NEEDS_REVIEW"
    return student


def build_dashboard_summary(students):
    return {
        "total_advisees": len(students),
        "missing_advisee_report_matches": sum(1 for student in students if not student.dashboard_has_advisee_report),
        "missing_eligibility_data": sum(1 for student in students if student.dashboard_missing_eligibility),
        "probation_at_risk_count": sum(1 for student in students if student.dashboard_at_risk),
        "english_attention_count": sum(1 for student in students if getattr(student, "dashboard_english_attention", False)),
        "unresolved_rule_warnings_count": sum(1 for student in students if student.dashboard_unresolved_warnings),
        "ready_for_progression_count": sum(1 for student in students if student.dashboard_progression_ready),
        "needs_projection_review_count": sum(1 for student in students if student.dashboard_needs_projection_review),
    }


def get_filter_choices(students):
    specializations = sorted({student.display_specialization for student in students if student.display_specialization != "—"})
    levels = sorted({student.display_academic_level for student in students if student.display_academic_level != "—"})
    eligibility_statuses = sorted({student.display_eligibility_status for student in students if student.display_eligibility_status not in {"", "Missing"}})
    return {
        "specializations": specializations,
        "levels": levels,
        "eligibility_statuses": eligibility_statuses,
    }


def filter_students(students, filters):
    query = _safe_str(filters.get("q")).lower()
    specialization = _safe_str(filters.get("specialization"))
    level = _safe_str(filters.get("level"))
    eligibility_status = _safe_str(filters.get("eligibility_status"))
    probation = filters.get("probation") == "1"
    missing_english = filters.get("missing_english") == "1"
    at_risk = filters.get("at_risk") == "1"
    projection_status = _safe_str(filters.get("projection_status"))
    unresolved_warnings = filters.get("unresolved_warnings") == "1"

    results = []
    for student in students:
        haystack = " ".join(
            [
                _safe_str(student.student_name),
                _safe_str(student.student_id),
                _safe_str(student.display_specialization),
                _safe_str(student.display_status_code),
                _safe_str(student.display_eligibility_status),
            ]
        ).lower()
        if query and query not in haystack:
            continue
        if specialization and student.display_specialization != specialization:
            continue
        if level and student.display_academic_level != level:
            continue
        if eligibility_status and student.display_eligibility_status != eligibility_status:
            continue
        if probation and not (student.is_on_probation or student.display_probation_status not in {"", "—"}):
            continue
        if missing_english and not student.dashboard_missing_english:
            continue
        if at_risk and not student.dashboard_at_risk:
            continue
        if unresolved_warnings and not student.dashboard_unresolved_warnings:
            continue
        if projection_status == "pending" and not student.dashboard_needs_projection_review:
            continue
        if projection_status == "ready" and student.dashboard_needs_projection_review:
            continue
        results.append(student)
    return results
