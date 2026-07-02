"""
Advisee workspace CGPA scenario calculator (read-only; no persistence).
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from apps.advising.course_equivalencies import canonicalize_advising_course_code
from apps.advising.course_profile_services import TAG_PRACTICAL_ONLY, course_advising_profile_service
from apps.advising.evaluation_resolvers import AdvisingContextBuilder, AdvisingEvaluationContext, _normalize_level
from apps.advising.models import AdvisingStudentProfile
from apps.advising.projection_engine import (
    GRADE_POINTS,
    _attempt_grade_points,
    _canonical_latest_attempts,
    _decimal,
    _weighted_gpa,
    resolve_projection_credit_hours,
)
from apps.advising.projection_services import merged_current_registration_rows_for_profile
from apps.advising.timetable_import import canonical_registration_course_code

_PRACTICAL_SUFFIX_RE = re.compile(r"^[A-Z]{2,8}\d{3,5}P$")

ADVISING_CGPA_LETTER_GRADES: tuple[str, ...] = (
    "A",
    "A-",
    "B+",
    "B",
    "B-",
    "C+",
    "C",
    "C-",
    "D+",
    "D",
    "F",
)


def _raw_registration_codes_for_base(profile: AdvisingStudentProfile, base_code: str) -> list[str]:
    out: list[str] = []
    for raw in profile.current_registrations.values_list("course_code", flat=True):
        code = (raw or "").strip().upper().replace(" ", "")
        if code and canonical_registration_course_code(code) == base_code:
            out.append(code)
    return out


def _is_standalone_practical_only_registration(profile: AdvisingStudentProfile, canonical_code: str) -> bool:
    raw_codes = _raw_registration_codes_for_base(profile, canonical_code)
    if not raw_codes:
        return False
    if any(not _PRACTICAL_SUFFIX_RE.match(code) for code in raw_codes):
        return False
    return all(_PRACTICAL_SUFFIX_RE.match(code) for code in raw_codes)


def _is_practical_only_catalog_course(code: str) -> bool:
    profile = course_advising_profile_service.get_course_profile_by_code(code)
    if not profile:
        return False
    effective_tags = profile.get("effective_tags") or []
    return TAG_PRACTICAL_ONLY in effective_tags


def _current_level_course_codes(context: AdvisingEvaluationContext) -> set[str]:
    level_key = context.current_level_key or ""
    codes: set[str] = set()
    for plan_course in context.curriculum_courses or []:
        if not plan_course.active or not plan_course.course_id:
            continue
        if _normalize_level(plan_course.level_bucket or "") != level_key:
            continue
        canonical = canonicalize_advising_course_code(plan_course.entry_code)
        if canonical:
            codes.add(canonical)
    return codes


def gpa_counting_registration_rows(
    profile: AdvisingStudentProfile,
    context: AdvisingEvaluationContext,
) -> list[dict[str, Any]]:
    level_codes = _current_level_course_codes(context)
    rows: list[dict[str, Any]] = []
    for row in merged_current_registration_rows_for_profile(profile):
        code = canonicalize_advising_course_code(row.get("course_code") or "")
        if not code:
            continue
        if _is_standalone_practical_only_registration(profile, code):
            continue
        if _is_practical_only_catalog_course(code):
            continue
        credit_hours, credit_source = resolve_projection_credit_hours(code, context)
        if credit_hours <= 0:
            continue
        rows.append(
            {
                "course_code": code,
                "course_title": row.get("course_title") or code,
                "credit_hours": credit_hours,
                "credit_source": credit_source,
                "counts_toward_level": code in level_codes,
                "grade_field_name": cgpa_grade_field_name(code),
            }
        )
    return rows


def _normalize_grade_map(grade_by_code: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw_code, grade in (grade_by_code or {}).items():
        code = canonicalize_advising_course_code(raw_code)
        letter = (grade or "").strip().upper()
        if code and letter in GRADE_POINTS:
            out[code] = letter
    return out


def _attempt_credits(code: str, attempt, context: AdvisingEvaluationContext) -> Decimal:
    cred = _decimal(getattr(attempt, "credit_hours", None))
    if cred > 0:
        return cred
    credit_hours, _source = resolve_projection_credit_hours(code, context)
    return credit_hours


def _accumulate_quality_credits(
    *,
    codes: set[str],
    grade_by_code: dict[str, str],
    latest: dict[str, Any],
    context: AdvisingEvaluationContext,
) -> tuple[Decimal, Decimal]:
    quality = Decimal("0")
    credits = Decimal("0")
    for code in sorted(codes):
        if code in grade_by_code:
            letter = grade_by_code[code]
            points = GRADE_POINTS.get(letter)
            if points is None:
                continue
            credit_hours, _source = resolve_projection_credit_hours(code, context)
        else:
            attempt = latest.get(code)
            if not attempt or getattr(attempt, "withdrawn", False):
                continue
            points = _attempt_grade_points(attempt)
            if points is None:
                continue
            credit_hours = _attempt_credits(code, attempt, context)
        if credit_hours <= 0:
            continue
        quality += credit_hours * points
        credits += credit_hours
    return quality, credits


def compute_cgpa_scenario(
    context: AdvisingEvaluationContext,
    grade_by_code: dict[str, str],
) -> dict[str, Any]:
    grades = _normalize_grade_map(grade_by_code)
    latest = _canonical_latest_attempts(context.latest_attempt_by_course)
    warnings: list[str] = []

    if not grades:
        return {
            "semester_gpa": None,
            "level_cgpa": None,
            "overall_cgpa": None,
            "warnings": ["Select expected grades for at least one registered course."],
            "has_transcript_baseline": bool(latest),
        }

    if not latest:
        warnings.append(
            "Transcript baseline is limited; expected level and overall CGPA may be incomplete."
        )

    registered_codes = set(grades.keys())
    sem_quality, sem_credits = _accumulate_quality_credits(
        codes=registered_codes,
        grade_by_code=grades,
        latest={},
        context=context,
    )
    semester_gpa = _weighted_gpa(quality_points=sem_quality, credits=sem_credits)

    level_codes = _current_level_course_codes(context)
    level_scope = set(level_codes) | {code for code in registered_codes if code in level_codes}
    level_cgpa = None
    if not level_codes:
        warnings.append("No curriculum mapping for the current level; expected level CGPA is unavailable.")
    elif not level_scope:
        warnings.append("No current-level courses found for level CGPA.")
    else:
        level_quality, level_credits = _accumulate_quality_credits(
            codes=level_scope,
            grade_by_code=grades,
            latest=latest,
            context=context,
        )
        level_cgpa = _weighted_gpa(quality_points=level_quality, credits=level_credits)

    overall_codes = set(latest.keys()) | registered_codes
    overall_quality, overall_credits = _accumulate_quality_credits(
        codes=overall_codes,
        grade_by_code=grades,
        latest=latest,
        context=context,
    )
    overall_cgpa = _weighted_gpa(quality_points=overall_quality, credits=overall_credits)
    if not latest and overall_cgpa is None:
        warnings.append("Overall CGPA requires transcript history or registered scenario grades.")

    return {
        "semester_gpa": semester_gpa,
        "level_cgpa": level_cgpa,
        "overall_cgpa": overall_cgpa,
        "warnings": warnings,
        "has_transcript_baseline": bool(latest),
        "registered_count": len(registered_codes),
    }


def cgpa_grade_field_name(course_code: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9]+", "_", course_code or "").strip("_")
    return f"cgpa_{safe}_grade"


def read_cgpa_grades_from_post(post, rows: list[dict[str, Any]]) -> dict[str, str]:
    selected: dict[str, str] = {}
    for row in rows:
        code = row["course_code"]
        field = cgpa_grade_field_name(code)
        value = (post.get(field) or "").strip().upper()
        if value:
            selected[code] = value
    return selected


def build_cgpa_calculator_context(
    student: AdvisingStudentProfile,
    *,
    post=None,
) -> dict[str, Any]:
    context = AdvisingContextBuilder().build(student=student)
    rows = gpa_counting_registration_rows(student, context)
    selected_grades = read_cgpa_grades_from_post(post, rows) if post is not None else {}
    result = None
    error = ""

    if post is not None and post.get("action") == "cgpa_calculate":
        if not rows:
            error = "No GPA-counting current registrations are available. Import a timetable first."
        else:
            missing = [row["course_code"] for row in rows if row["course_code"] not in selected_grades]
            invalid = [
                row["course_code"]
                for row in rows
                if row["course_code"] in selected_grades and selected_grades[row["course_code"]] not in GRADE_POINTS
            ]
            if missing:
                error = "Select an expected grade for each listed course before calculating."
            elif invalid:
                error = "One or more selected grades are not valid."
            else:
                result = compute_cgpa_scenario(context, selected_grades)

    display_rows = []
    for row in rows:
        item = dict(row)
        item["selected_grade"] = selected_grades.get(row["course_code"], "")
        display_rows.append(item)

    return {
        "cgpa_calculator_rows": display_rows,
        "cgpa_calculator_result": result,
        "cgpa_calculator_error": error,
        "cgpa_selected_grades": selected_grades,
        "cgpa_grade_choices": ADVISING_CGPA_LETTER_GRADES,
    }
