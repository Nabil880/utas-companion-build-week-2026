"""
Deterministic projected registration engine (v1).

Produces auditable course recommendations from curriculum, transcript history,
catalog prerequisites, and persisted rule evaluators (via in-memory re-evaluation
for the final candidate set).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
import re
from typing import Any

from django.conf import settings as django_settings
from django.db.models import Max

from apps.catalog.models import Course

from .evaluation_persistence import evaluate_student_profile, get_latest_evaluation_run, is_evaluation_stale
from .evaluation_resolvers import AdvisingContextBuilder, PolicyResolver, _normalize_level
from .models import (
    CourseAdvisingMeta,
    CurriculumPlanCourse,
    StudentCurrentRegistration,
    StudentProjectionExclusion,
    StudentProjectionItem,
)
from .policy_registry import DEFAULT_POLICY_PACK_CODE
from .policy_services import get_active_policy_version
from .projection_course_labels import plan_course_row_is_elective_for_projection
from .timetable_import import canonical_registration_course_code, frozenset_canonical_course_codes


# Recommendation status (top-level)
STATUS_READY = "READY"
STATUS_READY_WITH_WARNINGS = "READY_WITH_WARNINGS"
STATUS_LIMITED = "LIMITED"
STATUS_BLOCKED = "BLOCKED"
STATUS_PENDING_DATA = "PENDING_DATA"

DEFAULT_PROJECTION_CREDIT_HOURS = Decimal("3")

PROJECTION_COURSE_CODE_ALIASES = {
    # Workbook typo / legacy code. The catalog and real transcript code is MATH3121.
    "MATH3120": "MATH3121",
    # Legacy transcript rows may still show MATH2100; official CE curriculum and catalog use MATH2110.
    # Normalize only for identity matching — do not use this map inside canonical curriculum repair.
    "MATH2100": "MATH2110",
}


@dataclass
class ProjectionEngineConfig:
    target_term: str
    max_recommended_courses_per_student: int = 8
    include_failed_repeats_first: bool = True
    include_mixed_level_if_allowed: bool = True


@dataclass(frozen=True)
class ProjectionStageContext:
    current_stage: int | None
    stage_by_plan_course_id: dict[int, int]
    stage_by_course_code: dict[str, int]
    source: str


@dataclass(frozen=True)
class ElectiveSlotContext:
    total_slots: int
    consumed_passed: int
    consumed_registered: int
    remaining_for_projection: int
    eligible_codes: set[str]
    bucket_key: str = "current_level_electives"
    capacity_source: str = "default_one_slot_bucket"


@dataclass(frozen=True)
class ProjectedLevelGpaContext:
    baseline_level_gpa: Decimal | None
    projected_level_gpa: Decimal | None
    baseline_credits: Decimal
    projected_credits: Decimal
    projected_registered_codes: list[str]
    threshold: Decimal | None
    threshold_attainable: bool
    source: str


@dataclass(frozen=True)
class ResolvedCurrentLevelCourseState:
    plan_course: CurriculumPlanCourse
    course: Course | None
    canonical_course_code: str
    display_code: str
    title: str
    course_type_name: str
    requirement_type: str
    passed: bool
    registered: bool
    not_done: bool
    satisfied_by_alias_or_equivalent: bool
    projected_eligible: bool
    not_projectable_reason: str
    stage: int | None


GRADE_POINTS = {
    "A": Decimal("4.0"),
    "A-": Decimal("3.7"),
    "B+": Decimal("3.3"),
    "B": Decimal("3.0"),
    "B-": Decimal("2.7"),
    "C+": Decimal("2.3"),
    "C": Decimal("2.0"),
    "C-": Decimal("1.7"),
    "D+": Decimal("1.3"),
    "D": Decimal("1.0"),
    "F": Decimal("0.0"),
    "FW": Decimal("0.0"),
}


def config_from_settings(settings_obj, target_term: str) -> ProjectionEngineConfig:
    return ProjectionEngineConfig(
        target_term=target_term,
        max_recommended_courses_per_student=getattr(settings_obj, "max_recommended_courses_per_student", None) or 8,
        include_failed_repeats_first=getattr(settings_obj, "include_failed_repeats_first", True),
        include_mixed_level_if_allowed=getattr(settings_obj, "include_mixed_level_if_allowed", True),
    )


def config_to_dict(cfg: ProjectionEngineConfig) -> dict[str, Any]:
    return {
        "target_term": cfg.target_term,
        "max_recommended_courses_per_student": cfg.max_recommended_courses_per_student,
        "include_failed_repeats_first": cfg.include_failed_repeats_first,
        "include_mixed_level_if_allowed": cfg.include_mixed_level_if_allowed,
    }


def _decimal(value) -> Decimal:
    if value in ("", None):
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _decimal_or_none(value) -> Decimal | None:
    if value in ("", None):
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _bool_or_none(value):
    if value in ("", None):
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "1", "yes"}:
        return True
    if text in {"false", "0", "no"}:
        return False
    return None


def _course_meta_map(courses: list[Course]) -> dict[int, CourseAdvisingMeta]:
    metas = CourseAdvisingMeta.objects.filter(course__in=courses).select_related("course")
    return {meta.course_id: meta for meta in metas}


def _norm_course_code(code: str) -> str:
    normalized = (code or "").strip().upper().replace(" ", "")
    return PROJECTION_COURSE_CODE_ALIASES.get(normalized, normalized)


def canonical_projection_course_code(code: str) -> str:
    return _norm_course_code(code)


def _canonical_course_code_set(codes) -> set[str]:
    return {_norm_course_code(code) for code in (codes or []) if _norm_course_code(code)}


def history_passed_course_codes_from_attempts(course_attempts) -> set[str]:
    """
    Canonical course codes with at least one *passed* attempt in the full transcript attempt list.

    This is not the same as "latest attempt is a pass" (used for plan row completion / current-level
    display). Prerequisite satisfaction in Projection Engine v2 includes this set so a prior-term pass
    still counts even when a later attempt failed or was withdrawn.
    """
    from apps.advising.course_equivalencies import canonicalize_advising_course_code

    out: set[str] = set()
    for att in course_attempts or []:
        if not getattr(att, "passed", False):
            continue
        c = canonicalize_advising_course_code(getattr(att, "course_code", "") or "")
        if c:
            out.add(c)
    return out


def _raw_stage_from_recommended_semester(value: str) -> int | None:
    text = str(value or "").strip().upper()
    if not text:
        return None
    # Handles values like "Semester 3", "Sem 4", "Year 2", "Y2", and plain numeric buckets.
    sem = re.search(r"\b(?:SEMESTER|SEM)\s*(\d{1,2})\b", text)
    if sem:
        return int(sem.group(1))
    year = re.search(r"\b(?:YEAR|Y)\s*(\d{1,2})\b", text)
    if year:
        return int(year.group(1))
    plain = re.fullmatch(r"\d{1,2}", text)
    if plain:
        return int(plain.group(0))
    ordinal = re.search(r"\b(\d{1,2})(?:ST|ND|RD|TH)?\s+YEAR\b", text)
    if ordinal:
        return int(ordinal.group(1))
    return None


def _raw_stage_from_course_code(code: str) -> int | None:
    match = re.search(r"(\d{4,5})", _norm_course_code(code))
    if not match:
        return None
    digits = match.group(1)
    if len(digits) < 2:
        return None
    return int(digits[:2])


def _build_projection_stage_context(context, *, registered_codes: set[str]) -> ProjectionStageContext:
    """
    Derive a practical in-level stage frontier from curriculum rows.

    Preference order is explicit curriculum semester/year text, then UTAS-style course-code
    stage prefixes (e.g. 11xx before 12xx), then deterministic display order if no stage
    metadata exists for the level.
    """
    current_level_key = context.current_level_key or ""
    rows = [
        pc
        for pc in (getattr(context, "curriculum_courses", []) or [])
        if pc.active and pc.course_id and _normalize_level(pc.level_bucket or "") == current_level_key
    ]
    rows.sort(key=lambda pc: (pc.display_order, pc.course.code if pc.course_id else "", pc.pk or 0))
    raw_by_pk: dict[int, int | None] = {}
    source = "unresolved"
    for pc in rows:
        raw = _raw_stage_from_recommended_semester(pc.recommended_semester)
        if raw is not None:
            source = "recommended_semester"
        else:
            raw = _raw_stage_from_course_code(pc.course.code if pc.course_id else pc.entry_code)
            if raw is not None and source == "unresolved":
                source = "course_code"
        raw_by_pk[pc.pk] = raw

    if not rows:
        return ProjectionStageContext(current_stage=None, stage_by_plan_course_id={}, stage_by_course_code={}, source=source)

    if all(raw is None for raw in raw_by_pk.values()):
        stage_by_pk = {pc.pk: idx + 1 for idx, pc in enumerate(rows)}
        source = "display_order"
    else:
        filled_raw: dict[int, int | None] = dict(raw_by_pk)
        last_seen: int | None = None
        for pc in rows:
            if filled_raw[pc.pk] is None:
                filled_raw[pc.pk] = last_seen
            else:
                last_seen = filled_raw[pc.pk]
        next_seen: int | None = None
        for pc in reversed(rows):
            if filled_raw[pc.pk] is None:
                filled_raw[pc.pk] = next_seen
            else:
                next_seen = filled_raw[pc.pk]
        unique_raw = sorted({raw for raw in filled_raw.values() if raw is not None})
        ordinal_by_raw = {raw: idx + 1 for idx, raw in enumerate(unique_raw)}
        stage_by_pk = {pk: ordinal_by_raw.get(raw) for pk, raw in filled_raw.items() if raw is not None}

    stage_by_code = {_norm_course_code(pc.course.code): stage for pc in rows if (stage := stage_by_pk.get(pc.pk)) is not None}
    active_codes = _canonical_course_code_set(registered_codes)
    active_codes.update(_canonical_course_code_set(getattr(context, "latest_attempt_by_course", {}).keys()))
    attempted_stages = [stage_by_code[code] for code in active_codes if code in stage_by_code]
    current_stage = max(attempted_stages) if attempted_stages else (min(stage_by_pk.values()) if stage_by_pk else None)
    return ProjectionStageContext(
        current_stage=current_stage,
        stage_by_plan_course_id={pk: stage for pk, stage in stage_by_pk.items() if stage is not None},
        stage_by_course_code=stage_by_code,
        source=source,
    )


def _within_current_projection_stage_window(plan_course, stage_context: ProjectionStageContext) -> bool:
    if stage_context.current_stage is None:
        return True
    row_stage = stage_context.stage_by_plan_course_id.get(plan_course.pk)
    if row_stage is None:
        return True
    return row_stage <= stage_context.current_stage + 1


def _elective_bucket_key(plan_course) -> str:
    level = _normalize_level(plan_course.level_bucket or "") or "LEVEL"
    # There is no persisted bucket id yet. Keep one explicit bucket per level/type so
    # elective choice rows do not become independent slots.
    return f"{level}:ELECTIVE"


def _elective_capacity_hint(plan_courses: list) -> tuple[int | None, str]:
    for pc in plan_courses:
        text = " ".join(str(getattr(pc, "notes", "") or "").strip().lower().split())
        if not text:
            continue
        match = re.search(r"(?:slots?|capacity|choose)\s*[:=]?\s*(\d{1,2})", text)
        if match:
            return max(int(match.group(1)), 0), "curriculum_notes"
    return None, ""


def _plan_course_satisfying_codes(plan_course) -> set[str]:
    codes = {_norm_course_code(plan_course.entry_code)}
    for related in (
        getattr(plan_course, "course", None),
        getattr(plan_course, "equivalent_course", None),
        getattr(plan_course, "replacement_course", None),
    ):
        if related:
            codes.add(_norm_course_code(related.code))
    return {code for code in codes if code}


def build_resolved_current_level_course_states(
    context,
    *,
    stage_context: ProjectionStageContext,
    registered_codes: set[str],
    passed_codes: set[str],
) -> list[ResolvedCurrentLevelCourseState]:
    current_level_key = context.current_level_key or ""
    registered = _canonical_course_code_set(registered_codes)
    passed = _canonical_course_code_set(passed_codes)
    states: list[ResolvedCurrentLevelCourseState] = []
    for pc in (getattr(context, "curriculum_courses", []) or []):
        if not pc.active or _normalize_level(pc.level_bucket or "") != current_level_key:
            continue
        canonical = _norm_course_code(pc.entry_code)
        satisfying_codes = _plan_course_satisfying_codes(pc)
        passed_match = bool(satisfying_codes & passed)
        registered_match = bool((satisfying_codes & registered) - passed)
        not_done = not passed_match and not registered_match
        row_stage = stage_context.stage_by_plan_course_id.get(pc.pk)
        reason = ""
        eligible = not_done
        if not pc.course_id:
            eligible = False
            reason = "Curriculum row is not linked to the catalog, so it cannot be projected automatically."
        elif stage_context.current_stage is not None and row_stage is not None:
            if row_stage < stage_context.current_stage:
                if plan_course_row_is_elective_for_projection(pc):
                    eligible = False
                    reason = (
                        f"Not projectable because elective choice stage {row_stage} is earlier than the student's "
                        f"current in-level stage {stage_context.current_stage}."
                    )
            elif row_stage > stage_context.current_stage + 1:
                eligible = False
                reason = (
                    f"Not projectable because curriculum stage {row_stage} is beyond the allowed current/next-stage "
                    f"window from stage {stage_context.current_stage}."
                )
        if not not_done:
            eligible = False
            reason = "Already satisfied by passed transcript history." if passed_match else "Already satisfied by current registration."
        raw_codes = {_norm_course_code(pc.entry_code)}
        satisfied_by_alias_or_equivalent = bool((passed_match or registered_match) and not (satisfying_codes & raw_codes & (passed | registered)))
        states.append(
            ResolvedCurrentLevelCourseState(
                plan_course=pc,
                course=pc.course if pc.course_id else None,
                canonical_course_code=canonical,
                display_code=pc.entry_code,
                title=pc.entry_title,
                course_type_name=(pc.course_type_name or "").strip(),
                requirement_type=pc.requirement_type,
                passed=passed_match,
                registered=registered_match,
                not_done=not_done,
                satisfied_by_alias_or_equivalent=satisfied_by_alias_or_equivalent,
                projected_eligible=eligible,
                not_projectable_reason=reason,
                stage=row_stage,
            )
        )
    return states


def _current_level_plan_courses(context, stage_context: ProjectionStageContext) -> list:
    current_level_key = context.current_level_key or ""
    return [
        pc
        for pc in (getattr(context, "curriculum_courses", []) or [])
        if pc.active
        and pc.course_id
        and _normalize_level(pc.level_bucket or "") == current_level_key
        and _within_current_projection_stage_window(pc, stage_context)
    ]


def _build_elective_slot_context(context, *, stage_context: ProjectionStageContext, registered_codes: set[str], passed_codes: set[str]) -> ElectiveSlotContext:
    states = build_resolved_current_level_course_states(
        context,
        stage_context=stage_context,
        registered_codes=registered_codes,
        passed_codes=passed_codes,
    )
    elective_states = [
        state
        for state in states
        if state.course is not None
        and plan_course_row_is_elective_for_projection(state.plan_course)
        and _within_current_projection_stage_window(state.plan_course, stage_context)
    ]
    elective_codes = {state.canonical_course_code for state in elective_states}
    passed = {state.canonical_course_code for state in elective_states if state.passed}
    registered = {state.canonical_course_code for state in elective_states if state.registered and not state.passed}
    capacity_hint, capacity_source = _elective_capacity_hint([state.plan_course for state in elective_states])
    consumed = len(passed) + len(registered)
    total = capacity_hint if capacity_hint is not None else max(consumed, 1 if elective_states else 0)
    remaining = max(total - consumed, 0)
    return ElectiveSlotContext(
        total_slots=total,
        consumed_passed=len(passed),
        consumed_registered=len(registered),
        remaining_for_projection=remaining,
        eligible_codes=elective_codes,
        bucket_key=_elective_bucket_key(elective_states[0].plan_course) if elective_states else "current_level_electives",
        capacity_source=capacity_source or "default_one_slot_bucket",
    )


def _attempt_grade_points(attempt) -> Decimal | None:
    points = _decimal_or_none(getattr(attempt, "points", None))
    if points is not None:
        return points
    return GRADE_POINTS.get(str(getattr(attempt, "grade", "") or "").strip().upper())


def _weighted_gpa(*, quality_points: Decimal, credits: Decimal) -> Decimal | None:
    if credits <= 0:
        return None
    return (quality_points / credits).quantize(Decimal("0.01"))


def _projected_level_gpa_context(context, *, stage_context: ProjectionStageContext, registered_codes: set[str], progression) -> ProjectedLevelGpaContext:
    current_rows = _current_level_plan_courses(context, stage_context)
    current_codes = {_norm_course_code(pc.course.code) for pc in current_rows}
    latest_attempts = _canonical_latest_attempts(getattr(context, "latest_attempt_by_course", {}))
    registered_set = _canonical_course_code_set(registered_codes)
    quality = Decimal("0")
    credits = Decimal("0")
    for code in sorted(current_codes):
        if code in registered_set:
            continue
        attempt = latest_attempts.get(code)
        if not attempt or getattr(attempt, "withdrawn", False):
            continue
        points = _attempt_grade_points(attempt)
        attempt_credits = _decimal(getattr(attempt, "credit_hours", None))
        if points is None or attempt_credits <= 0:
            continue
        quality += attempt_credits * points
        credits += attempt_credits

    baseline_gpa = _weighted_gpa(quality_points=quality, credits=credits)
    projected_quality = quality
    projected_credits = credits
    projected_codes: list[str] = []
    for code in sorted(registered_set & current_codes):
        credit_hours, _source = resolve_projection_credit_hours(code, context)
        if credit_hours <= 0:
            continue
        projected_quality += credit_hours * Decimal("4.0")
        projected_credits += credit_hours
        projected_codes.append(code)

    projected_gpa = _weighted_gpa(quality_points=projected_quality, credits=projected_credits)
    progression_data = getattr(progression, "data_used", {}) or {}
    threshold = _decimal_or_none(progression_data.get("minimum_gpa"))
    return ProjectedLevelGpaContext(
        baseline_level_gpa=baseline_gpa,
        projected_level_gpa=projected_gpa,
        baseline_credits=credits,
        projected_credits=projected_credits,
        projected_registered_codes=projected_codes,
        threshold=threshold,
        threshold_attainable=bool(threshold is not None and projected_gpa is not None and projected_gpa >= threshold),
        source="current_level_latest_attempts_plus_registered_as_A",
    )


def _projected_level_gpa_allows_projection(*, progression, projected_gpa: ProjectedLevelGpaContext) -> bool:
    data = getattr(progression, "data_used", {}) or {}
    if data.get("gpa_basis") != "level_cgpa":
        return False
    if data.get("gpa_check_status") != "NOT_MET":
        return False
    if data.get("credit_check_status") not in {"MET", "NOT_APPLICABLE"}:
        return False
    return projected_gpa.threshold_attainable


def _current_level_completion_summary(
    context,
    *,
    states: list[ResolvedCurrentLevelCourseState],
    elective_slots: ElectiveSlotContext,
    projected_current_level_codes: set[str] | None = None,
) -> dict[str, Any]:
    projected = _canonical_course_code_set(projected_current_level_codes or set())
    outstanding: list[str] = []
    projectable_outstanding: list[str] = []
    non_projectable: list[dict[str, str]] = []
    projected_electives = len(projected & elective_slots.eligible_codes)
    remaining_elective_slots = max(elective_slots.remaining_for_projection - projected_electives, 0)
    for state in states:
        if plan_course_row_is_elective_for_projection(state.plan_course):
            continue
        if state.passed or state.registered or state.canonical_course_code in projected:
            continue
        outstanding.append(state.canonical_course_code)
        if state.projected_eligible:
            projectable_outstanding.append(state.canonical_course_code)
        elif state.not_projectable_reason:
            non_projectable.append(
                {
                    "course_code": state.canonical_course_code,
                    "reason": state.not_projectable_reason,
                }
            )
    return {
        "complete": not outstanding and remaining_elective_slots == 0,
        "outstanding_current_level_codes": sorted(outstanding),
        "projectable_outstanding_current_level_codes": sorted(projectable_outstanding),
        "non_projectable_current_level": non_projectable,
        "remaining_elective_slots": remaining_elective_slots,
    }


def _pairing_groups_covered_by_registration(registered_codes: frozenset[str]) -> set[str]:
    """Pairing groups already represented by the student's current timetable registrations."""
    if not registered_codes:
        return set()
    raw = {canonical_registration_course_code(_norm_course_code(c)) for c in registered_codes if c}
    courses = Course.objects.filter(code__in=list(raw)).only("pk")
    pk_list = list(courses.values_list("pk", flat=True))
    if not pk_list:
        return set()
    groups: set[str] = set()
    for g in CourseAdvisingMeta.objects.filter(course_id__in=pk_list).values_list(
        "theory_practical_pairing_group", flat=True
    ):
        text = (g or "").strip()
        if text:
            groups.add(text)
    return groups


def _load_prerequisite_policy_flags() -> dict[str, Any]:
    resolver = PolicyResolver(DEFAULT_POLICY_PACK_CODE)
    prereq_rule = resolver.first_group_value("prerequisite_coreg")
    repeat_rule = resolver.first_group_value("repeat_to_improve")
    payload = prereq_rule.json_value if prereq_rule else {}
    repeat_payload = repeat_rule.json_value if repeat_rule else {}
    pair_required = payload.get("theory_practical_pairing_required")
    pair_advised = payload.get("theory_practical_advised_together")
    return {
        "same_semester_exception_allowed": payload.get("same_semester_prerequisite_exception_allowed") is True,
        "pair_together": (pair_required is True) or (pair_advised is True),
        "special_approval_required": payload.get("special_approval_required") is True,
        "repeat_passed_allowed": repeat_payload.get("repeat_passed_course_allowed") is True,
        "prerequisite_must_have_been_attempted_before": _bool_or_none(payload.get("prerequisite_must_have_been_attempted_before")),
        "prerequisite_must_be_failed_or_not_passed": _bool_or_none(payload.get("prerequisite_must_be_failed_or_not_passed")),
    }


def _group_attempts(course_attempts) -> dict[str, list]:
    from apps.advising.course_equivalencies import canonicalize_advising_course_code

    by_code: dict[str, list] = defaultdict(list)
    for attempt in course_attempts:
        by_code[canonicalize_advising_course_code(attempt.course_code)].append(attempt)
    return by_code


def _canonical_latest_attempts(latest_attempt_by_course: dict) -> dict[str, Any]:
    from apps.advising.course_equivalencies import canonicalize_advising_course_code

    by_code: dict[str, Any] = {}
    for code, attempt in (latest_attempt_by_course or {}).items():
        canonical = canonicalize_advising_course_code(code)
        if canonical:
            by_code[canonical] = attempt
    return by_code


def _prerequisite_resolved_for_course(
    *,
    course: Course,
    passed_codes: set[str],
    selected_codes: set[str],
    attempts_by_course: dict[str, list],
    policy_flags: dict[str, Any],
) -> tuple[bool, list[str], bool, str | None]:
    """
    Returns (ok, missing_prereq_codes, same_semester_exception_used, detail).
    Mirrors PrerequisiteEvaluator branch for same-semester exceptions.
    """
    prereqs = list(course.prerequisites.all())
    if not prereqs:
        return True, [], False, None

    same_sem_allowed = policy_flags["same_semester_exception_allowed"]
    attempted_before_required = policy_flags["prerequisite_must_have_been_attempted_before"]
    failed_before_required = policy_flags["prerequisite_must_be_failed_or_not_passed"]
    same_semester_used = False

    missing: list[str] = []
    for prereq in prereqs:
        prereq_code = _norm_course_code(prereq.code)
        if prereq_code in passed_codes:
            continue
        historical = attempts_by_course.get(prereq_code, [])
        has_attempted_before = bool(historical)
        has_passed_before = any(a.passed for a in historical)
        prereq_attempt_ok = True
        if attempted_before_required is True and not has_attempted_before:
            prereq_attempt_ok = False
        if failed_before_required is True and (not has_attempted_before or has_passed_before):
            prereq_attempt_ok = False

        if prereq_code in selected_codes and same_sem_allowed and prereq_attempt_ok:
            same_semester_used = True
            continue
        missing.append(prereq_code)

    detail = None
    if same_semester_used and not missing:
        detail = "Same-semester prerequisite exception applies for co-registered prerequisites."
    return (not missing), sorted(missing), same_semester_used, detail


def _rule_item_dict(items: list | None, rule_code: str):
    if not items:
        return None
    for item in items:
        if getattr(item, "rule_code", None) == rule_code:
            return item
    return None


def _collect_rule_flags_from_run(evaluation_run) -> list[dict[str, Any]]:
    if not evaluation_run:
        return [{"code": "evaluation_missing", "message": "No persisted evaluation run.", "severity": "high"}]
    flags = []
    for item in evaluation_run.items.all():
        if item.status in {"BLOCK", "WARN", "UNKNOWN"}:
            flags.append(
                {
                    "rule_code": item.rule_code,
                    "status": item.status,
                    "short_reason": item.short_reason,
                    "severity": item.severity,
                }
            )
    return flags


def _recommendation_category(*, source_bucket: str, reason_code: str, mixing_used: bool, pairing_tag: bool) -> str:
    if pairing_tag:
        return "paired_with_theory_or_practical"
    if source_bucket == StudentProjectionItem.SOURCE_FAILED_RECOVERY or reason_code == StudentProjectionItem.REASON_FAILED_REQUIRED_RETAKE:
        return "failed_retry"
    if source_bucket == StudentProjectionItem.SOURCE_REPEAT_TO_IMPROVE or reason_code == StudentProjectionItem.REASON_REPEAT_TO_IMPROVE:
        return "repeat_to_improve"
    if mixing_used:
        return "progression_mix"
    if source_bucket == StudentProjectionItem.SOURCE_SUPPORT_ELECTIVE:
        return "elective_candidate"
    if source_bucket == StudentProjectionItem.SOURCE_NEXT_LEVEL:
        return "progression_mix"
    return "required_next"


def _ensure_baseline_evaluation(student):
    evaluation_run = get_latest_evaluation_run(student=student)
    if evaluation_run is None or is_evaluation_stale(student=student):
        evaluation_run, _ = evaluate_student_profile(student=student, persist=True)
    return evaluation_run


def _snapshot_rule_items(evaluation_run) -> list:
    return list(evaluation_run.items.all()) if evaluation_run else []


def _rule_items_from_evaluation(evaluation) -> list:
    return list(getattr(evaluation, "results", []) or [])


@lru_cache(maxsize=1)
def _projection_workbook_credit_map() -> dict[str, Decimal]:
    """Best-effort workbook credit cache for projection simulation only."""
    try:
        from apps.catalog.eece_workbook import default_workbook_path, load_workbook_courses

        workbook_path = default_workbook_path(Path(django_settings.BASE_DIR))
        if not workbook_path.is_file():
            return {}
        info, _ = load_workbook_courses(workbook_path)
    except Exception:
        return {}
    out: dict[str, Decimal] = {}
    for code, row in info.items():
        if row.credit_hours is not None:
            out[_norm_course_code(code)] = Decimal(str(row.credit_hours))
    return out


def resolve_projection_credit_hours(course_code: str, context) -> tuple[Decimal, str]:
    """
    Projection-only credit-hour lookup for optimistic current registrations.

    Does not mutate catalog, transcript attempts, or persisted baseline evaluation data.
    """
    code = _norm_course_code(course_code)
    if not code:
        return DEFAULT_PROJECTION_CREDIT_HOURS, "fallback_default_3"

    course = Course.objects.filter(code=code).only("credit_hours").first()
    if course:
        return _decimal(course.credit_hours) or DEFAULT_PROJECTION_CREDIT_HOURS, "catalog"

    for plan_course in getattr(context, "curriculum_courses", []) or []:
        if _norm_course_code(getattr(plan_course, "entry_code", "")) != code:
            continue
        for related in (getattr(plan_course, "course", None), getattr(plan_course, "equivalent_course", None), getattr(plan_course, "replacement_course", None)):
            if related and related.credit_hours is not None:
                return _decimal(related.credit_hours) or DEFAULT_PROJECTION_CREDIT_HOURS, "curriculum"

    workbook_credit = _projection_workbook_credit_map().get(code)
    if workbook_credit is not None:
        return workbook_credit, "workbook"

    return DEFAULT_PROJECTION_CREDIT_HOURS, "fallback_default_3"


def _optimistic_registered_credit_sources(context) -> list[dict[str, str]]:
    registered_codes = sorted(_canonical_course_code_set(getattr(context, "currently_registered_codes", frozenset()) or []))
    out = []
    for code in registered_codes:
        credit_hours, source_label = resolve_projection_credit_hours(code, context)
        out.append(
            {
                "course_code": code,
                "credit_hours": str(credit_hours),
                "source_label": source_label,
            }
        )
    return out


def _optimistic_registered_attempts(context) -> list[dict[str, Any]]:
    """
    Projection-only assumption: current timetable registrations are treated as passable
    with the highest available grade. The persisted baseline evaluation remains unchanged.
    """
    registered_codes = sorted(_canonical_course_code_set(getattr(context, "currently_registered_codes", frozenset()) or []))
    if not registered_codes:
        return []

    courses_by_code = {c.code: c for c in Course.objects.filter(code__in=registered_codes)}
    titles_by_code = {
        _norm_course_code(row.get("course_code") or ""): (row.get("course_title") or "")
        for row in (context.snapshot_data.get("currently_registered") or [])
    }
    overrides = []
    for code in registered_codes:
        course = courses_by_code.get(code)
        credit_hours, source_label = resolve_projection_credit_hours(code, context)
        overrides.append(
            {
                "course_code": code,
                "course_title": (course.title if course else titles_by_code.get(code)) or code,
                "credit_hours": str(credit_hours),
                "grade": "A",
                "result_status": "PASS",
                "passed": True,
                "failed": False,
                "withdrawn": False,
                "semester_label": "2099 Fall",
                "points": "4.0",
                "raw_line": f"PROJECTED_CURRENT_REGISTRATION_OPTIMISTIC_PASS credit_source={source_label}",
            }
        )
    return overrides


def _projection_simulation_items(student, context) -> list:
    overrides = _optimistic_registered_attempts(context)
    if not overrides:
        return []
    _, evaluation = evaluate_student_profile(
        student=student,
        simulation_overrides={
            "override_attempts": overrides,
            "currently_registered_codes": sorted(_canonical_course_code_set(getattr(context, "currently_registered_codes", frozenset()) or [])),
        },
        persist=False,
    )
    return _rule_items_from_evaluation(evaluation)


def _check_met_or_not_applicable(value: str | None) -> bool:
    return value in {"MET", "NOT_APPLICABLE", "", None}


def _only_english_missing(missing_requirements: list[str] | None) -> bool:
    missing = {str(item).strip().lower() for item in (missing_requirements or []) if str(item).strip()}
    return bool(missing) and missing <= {"confirmed english evidence", "english evaluation"}


def _progression_allows_projection(item) -> bool:
    if item and item.status == "PASS":
        return True
    data = getattr(item, "data_used", {}) or {}
    if not data:
        return False
    credit_ok = data.get("credit_check_status") == "MET"
    gpa_ok = _check_met_or_not_applicable(data.get("gpa_check_status"))
    english_status = data.get("english_check_status")
    missing = data.get("missing_requirements") or []
    return credit_ok and gpa_ok and english_status in {"NOT_MET", "MISSING_DATA"} and (not missing or _only_english_missing(missing))


def _mixing_allows_projection(item) -> bool:
    if item and item.status == "PASS":
        return True
    data = getattr(item, "data_used", {}) or {}
    if not data:
        return False
    allowed_flag = data.get("allowed")
    gpa_ok = _check_met_or_not_applicable(data.get("gpa_check_status"))
    english_status = data.get("english_check_status")
    return allowed_flag is True and gpa_ok and english_status in {"NOT_MET", "MISSING_DATA"}


def _english_only_projection_gate(item) -> bool:
    return bool(item and item.status != "PASS" and (getattr(item, "data_used", {}) or {}).get("english_check_status") in {"NOT_MET", "MISSING_DATA"})


def _repeat_to_improve_can_help(*, progression, repeat) -> bool:
    if not progression or _progression_allows_projection(progression):
        return False
    repeat_data = getattr(repeat, "data_used", {}) or {}
    if repeat_data.get("repeat_allowed") is not True:
        return False
    progression_data = getattr(progression, "data_used", {}) or {}
    return (
        progression_data.get("gpa_check_status") == "NOT_MET"
        and progression_data.get("credit_check_status") in {"MET", "NOT_APPLICABLE"}
    )


def _repeat_to_improve_promotion_gate(*, progression, repeat) -> dict[str, Any]:
    progression_data = getattr(progression, "data_used", {}) or {}
    repeat_data = getattr(repeat, "data_used", {}) or {}
    min_gpa = _decimal_or_none(progression_data.get("minimum_gpa"))
    allowed = (
        _repeat_to_improve_can_help(progression=progression, repeat=repeat)
        and progression_data.get("gpa_basis") == "level_cgpa"
        and repeat_data.get("repeat_allowed") is True
        and min_gpa is not None
    )
    return {
        "allowed": allowed,
        "minimum_gpa": min_gpa,
        "gpa_label": (progression_data.get("gpa_value_label") or "Level GPA").strip(),
        "credit_check_status": progression_data.get("credit_check_status") or "",
        "gpa_check_status": progression_data.get("gpa_check_status") or "",
        "gpa_basis": progression_data.get("gpa_basis") or "",
    }


def _level_cgpa_for_mixing_cap(student, context) -> Decimal | None:
    return (
        _decimal_or_none(getattr(student, "level_gpa", None))
        or _decimal_or_none(getattr(student, "cumulative_gpa", None))
        or _decimal_or_none((getattr(context, "snapshot_data", {}) or {}).get("level_gpa"))
    )


def _effective_max_course_context(*, student, context, cfg: ProjectionEngineConfig, progression_allows_projection: bool, mixing_allows_projection: bool) -> dict[str, Any]:
    mixing_cap_applies = bool(mixing_allows_projection and not progression_allows_projection)
    level_cgpa = _level_cgpa_for_mixing_cap(student, context)
    cap = 5 if level_cgpa is not None and level_cgpa > Decimal("3.0") else 4
    effective = cap if mixing_cap_applies else cfg.max_recommended_courses_per_student
    return {
        "effective_max_courses": effective,
        "configured_max_courses": cfg.max_recommended_courses_per_student,
        "mixing_cap_applies": mixing_cap_applies,
        "mixing_cap": cap if mixing_cap_applies else None,
        "level_cgpa_used": str(level_cgpa) if level_cgpa is not None else None,
        "source": "level_cgpa" if level_cgpa is not None else "default_mixing_cap_without_level_cgpa",
    }


def _has_blocking_high_rule_flag(flag: dict[str, Any]) -> bool:
    code = flag.get("rule_code") or flag.get("code")
    if code in {
        "english_requirement",
        "study_duration",
        "probation_undertaking",
        "withdrawal",
        "postponement",
    }:
        return False
    return flag.get("severity") == "high"


def build_projection_fingerprint(
    *,
    student,
    evaluation_run,
    curriculum_plan,
    settings,
    target_term: str,
    meta_stamp: str,
    engine_config: ProjectionEngineConfig,
) -> str:
    import hashlib
    import json

    current_registration_codes = sorted(
        _canonical_course_code_set(
            frozenset_canonical_course_codes(
                StudentCurrentRegistration.objects.filter(profile=student).values_list("course_code", flat=True)
            )
        )
    )
    payload = {
        "student_updated_at": student.updated_at.isoformat(),
        "latest_import_batch_id": student.latest_import_batch_id,
        "latest_transcript_artifact_id": student.latest_transcript_artifact_id,
        "current_registration_codes": current_registration_codes,
        "evaluation_run_id": evaluation_run.pk if evaluation_run else None,
        "evaluation_at": evaluation_run.evaluated_at.isoformat() if evaluation_run else "",
        "evaluation_fingerprint": evaluation_run.snapshot_fingerprint if evaluation_run else "",
        "policy_version_id": evaluation_run.policy_version_id if evaluation_run else None,
        "curriculum_plan_id": curriculum_plan.pk if curriculum_plan else None,
        "curriculum_updated_at": curriculum_plan.updated_at.isoformat() if curriculum_plan else "",
        "settings": {
            "min": settings.minimum_target_credits,
            "normal": settings.normal_target_credits,
            "upper": settings.upper_caution_credits,
            "max_courses": engine_config.max_recommended_courses_per_student,
            "mixed_level": engine_config.include_mixed_level_if_allowed,
        },
        "target_term": target_term,
        "meta_stamp": meta_stamp,
        "engine_config": config_to_dict(engine_config),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def generate_student_projection(
    *,
    student,
    settings,
    engine_config: ProjectionEngineConfig | None = None,
) -> dict[str, Any]:
    """
    Deterministic projection for one student. Does not persist DB rows.

    Returns a dict with keys aligned to persistence + UI:
      student_id, student_name, specialization, academic_level, target_term,
      predicted_courses, blocked_courses, deferred_courses,
      recommendation_status, recommendation_reasoning, rule_flags,
      evaluation_run_id, prerequisite_eval_snapshot (from in-memory eval of final set),
      confidence, warning_flags, candidate_summary, input_fingerprint, context_summary
    """
    from .models import ProjectionRun

    cfg = engine_config or config_from_settings(settings, target_term=ProjectionRun.TERM_ANY)

    context = AdvisingContextBuilder().build(student=student)
    evaluation_run = _ensure_baseline_evaluation(student)
    items_snapshot = _snapshot_rule_items(evaluation_run)
    projection_items_snapshot = _projection_simulation_items(student, context) or items_snapshot

    if not context.curriculum_plan:
        return _pending_payload(
            student=student,
            cfg=cfg,
            reason="No active curriculum plan for this specialization.",
            evaluation_run=evaluation_run,
            context=context,
            settings=settings,
        )

    policy_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)

    if not student.latest_transcript_artifact_id:
        flags = _collect_rule_flags_from_run(evaluation_run)
        flags.append({"code": "missing_transcript", "message": "No transcript artifact imported.", "severity": "high"})
        return {
            **_base_student_fields(student, cfg, context),
            "predicted_courses": [],
            "blocked_courses": [{"course_code": "", "block_reason_code": "PENDING_DATA", "block_reason_text": "Import a transcript to ground attempts and prerequisites."}],
            "deferred_courses": [],
            "recommendation_status": STATUS_PENDING_DATA,
            "recommendation_reasoning": "Transcript is required for deterministic projection.",
            "rule_flags": flags,
            "evaluation_run_id": evaluation_run.pk if evaluation_run else None,
            "baseline_policy_version_id": policy_version.pk if policy_version else None,
            "curriculum_version": context.curriculum_plan.curriculum_version if context.curriculum_plan else "",
            "prerequisite_eval_snapshot": None,
            "confidence": "ADVISOR_REVIEW",
            "warning_flags": ["No transcript"],
            "candidate_summary": {},
            "input_fingerprint": build_projection_fingerprint(
                student=student,
                evaluation_run=evaluation_run,
                curriculum_plan=context.curriculum_plan,
                settings=settings,
                target_term=cfg.target_term,
                meta_stamp="",
                engine_config=cfg,
            ),
            "context": context,
        }

    from .projection_engine_v2 import generate_projection_engine_v2

    return generate_projection_engine_v2(
        student=student,
        settings=settings,
        cfg=cfg,
        context=context,
        evaluation_run=evaluation_run,
        items_snapshot=items_snapshot,
        projection_items_snapshot=projection_items_snapshot,
    )



def _finalize_student_payload(
    *,
    student,
    cfg: ProjectionEngineConfig,
    context,
    settings,
    evaluation_run,
    policy_version,
    meta_stamp: str,
    included: list[dict],
    blocked: list[dict],
    deferred: list[dict],
    study_duration,
    probation,
    english,
    study_blocks: bool,
    prereq_snapshot: dict[str, Any] | None,
    total_credits: Decimal | None = None,
    plan_only_curriculum_rows: int = 0,
    optimistic_registered_credit_sources: list[dict[str, str]] | None = None,
    stage_context: ProjectionStageContext | None = None,
    elective_slots: ElectiveSlotContext | None = None,
    projected_level_gpa: ProjectedLevelGpaContext | None = None,
    current_level_completion_summary: dict[str, Any] | None = None,
    no_projection_reason: str = "",
    repeat_to_improve_analytical_candidates: list[dict[str, Any]] | None = None,
    effective_max_course_context: dict[str, Any] | None = None,
    current_level_course_states: list[ResolvedCurrentLevelCourseState] | None = None,
):
    rule_flags = _collect_rule_flags_from_run(evaluation_run)
    if probation and probation.status == "WARN":
        rule_flags.append({"code": "probation_undertaking", "message": probation.short_reason, "severity": "medium"})
    if study_duration and study_duration.status in {"BLOCK", "WARN", "UNKNOWN"}:
        rule_flags.append({"code": "study_duration", "message": study_duration.short_reason, "severity": "medium"})
    english_concern = english is not None and english.status != "PASS"
    if english_concern:
        rule_flags.append(
            {
                "code": "english_requirement",
                "message": (english.short_reason or "").strip() or "English requirement needs attention.",
                "severity": "medium",
            }
        )

    tc = total_credits if total_credits is not None else sum(_decimal(row.get("credits")) for row in included)

    recommendation_reasoning_parts = []
    if included:
        recommendation_reasoning_parts.append(f"{len(included)} course(s) selected for {cfg.target_term} totaling {tc} credits.")
    elif no_projection_reason:
        recommendation_reasoning_parts.append(no_projection_reason)
    else:
        recommendation_reasoning_parts.append("No courses could be placed within policy and configuration limits.")
    if blocked:
        recommendation_reasoning_parts.append(f"{len(blocked)} blockers recorded.")
    if deferred:
        recommendation_reasoning_parts.append(f"{len(deferred)} courses deferred (capacity or priority).")

    rec_status, confidence = _derive_status(
        included=included,
        blocked=blocked,
        deferred=deferred,
        rule_flags=rule_flags,
        study_blocks=study_blocks,
    )
    if english_concern:
        confidence = "ADVISOR_REVIEW"

    warning_flags = []
    if probation and probation.status == "WARN":
        warning_flags.append("Probation / undertaking advisory risk")
    if study_duration and study_duration.status == "WARN":
        warning_flags.append("Study duration warning")
    if study_duration and study_duration.status == "BLOCK":
        warning_flags.append(
            "Study duration policy flags a schedule/study-time risk; current-level recommendations are still shown when available."
        )
    if plan_only_curriculum_rows:
        warning_flags.append(
            f"{plan_only_curriculum_rows} curriculum row(s) are not linked to the catalog; "
            "deterministic projection only evaluates catalog-linked courses."
        )
    if english_concern:
        warning_flags.append(
            f"{StudentProjectionItem.WARNING_ENGLISH_GATE}: "
            "English requirement is not fully satisfied; review next-level picks with the student before registration."
        )
    if no_projection_reason:
        warning_flags.append(no_projection_reason)

    fingerprint = build_projection_fingerprint(
        student=student,
        evaluation_run=evaluation_run,
        curriculum_plan=context.curriculum_plan,
        settings=settings,
        target_term=cfg.target_term,
        meta_stamp=meta_stamp,
        engine_config=cfg,
    )

    return {
        **_base_student_fields(student, cfg, context),
        "predicted_courses": included,
        "blocked_courses": blocked,
        "deferred_courses": deferred,
        "recommendation_status": rec_status,
        "recommendation_reasoning": " ".join(recommendation_reasoning_parts),
        "rule_flags": rule_flags,
        "evaluation_run_id": evaluation_run.pk if evaluation_run else None,
        "baseline_policy_version_id": policy_version.pk if policy_version else None,
        "curriculum_version": context.curriculum_plan.curriculum_version if context.curriculum_plan else "",
        "prerequisite_eval_snapshot": prereq_snapshot,
        "confidence": confidence,
        "warning_flags": warning_flags,
        "optimistic_registered_credit_sources": optimistic_registered_credit_sources or [],
        "candidate_summary": {
            "included_count": len(included),
            "blocked_count": len(blocked),
            "deferred_count": len(deferred),
            "projected_credits": f"{tc:.2f}",
            "minimum_target_credits": settings.minimum_target_credits,
            "normal_target_credits": settings.normal_target_credits,
            "upper_caution_credits": settings.upper_caution_credits,
            "max_recommended_courses": cfg.max_recommended_courses_per_student,
            "effective_max_courses": (effective_max_course_context or {}).get("effective_max_courses", cfg.max_recommended_courses_per_student),
            "mixing_cap": effective_max_course_context or {},
            "stage_filter": {
                "source": stage_context.source if stage_context else "unresolved",
                "current_stage": stage_context.current_stage if stage_context else None,
                "allowed_same_level_stages": (
                    [stage_context.current_stage, stage_context.current_stage + 1]
                    if stage_context and stage_context.current_stage is not None
                    else []
                ),
            },
            "elective_slots": {
                "total_slots": elective_slots.total_slots if elective_slots else 0,
                "consumed_passed": elective_slots.consumed_passed if elective_slots else 0,
                "consumed_registered": elective_slots.consumed_registered if elective_slots else 0,
                "remaining_for_projection": elective_slots.remaining_for_projection if elective_slots else 0,
                "bucket_key": elective_slots.bucket_key if elective_slots else "",
                "capacity_source": elective_slots.capacity_source if elective_slots else "",
            },
            "projected_level_gpa": {
                "current_level_gpa_baseline": str(projected_level_gpa.baseline_level_gpa) if projected_level_gpa and projected_level_gpa.baseline_level_gpa is not None else None,
                "projected_level_gpa_with_registered_as_A": str(projected_level_gpa.projected_level_gpa) if projected_level_gpa and projected_level_gpa.projected_level_gpa is not None else None,
                "baseline_credits": str(projected_level_gpa.baseline_credits) if projected_level_gpa else "0",
                "projected_credits": str(projected_level_gpa.projected_credits) if projected_level_gpa else "0",
                "projected_registered_codes": projected_level_gpa.projected_registered_codes if projected_level_gpa else [],
                "threshold": str(projected_level_gpa.threshold) if projected_level_gpa and projected_level_gpa.threshold is not None else None,
                "threshold_attainable": projected_level_gpa.threshold_attainable if projected_level_gpa else False,
                "source": projected_level_gpa.source if projected_level_gpa else "",
            },
            "current_level_completion": current_level_completion_summary or {},
            "current_level_course_states": [
                {
                    "course_code": state.canonical_course_code,
                    "display_code": state.display_code,
                    "title": state.title,
                    "course_type_name": state.course_type_name,
                    "requirement_type": state.requirement_type,
                    "passed": state.passed,
                    "registered": state.registered,
                    "not_done": state.not_done,
                    "satisfied_by_alias_or_equivalent": state.satisfied_by_alias_or_equivalent,
                    "projected_eligible": state.projected_eligible,
                    "not_projectable_reason": state.not_projectable_reason,
                    "stage": state.stage,
                }
                for state in (current_level_course_states or [])
            ],
            "no_projection_reason": no_projection_reason,
            "repeat_to_improve_analytical_candidates": repeat_to_improve_analytical_candidates or [],
        },
        "input_fingerprint": fingerprint,
        "context": context,
    }


def _base_student_fields(student, cfg: ProjectionEngineConfig, context) -> dict[str, Any]:
    return {
        "student_id": student.student_id,
        "student_name": student.student_name or "",
        "specialization": student.specialization or (context.snapshot_data.get("specialization") if context else "") or "",
        "academic_level": student.academic_level or student.level or "",
        "target_term": cfg.target_term,
    }


def _pending_payload(*, student, cfg, reason, evaluation_run, context, settings) -> dict[str, Any]:
    from .models import ProjectionRun

    fp = build_projection_fingerprint(
        student=student,
        evaluation_run=evaluation_run,
        curriculum_plan=context.curriculum_plan,
        settings=settings,
        target_term=cfg.target_term,
        meta_stamp="",
        engine_config=cfg,
    )
    return {
        **_base_student_fields(student, cfg, context),
        "predicted_courses": [],
        "blocked_courses": [],
        "deferred_courses": [],
        "recommendation_status": STATUS_PENDING_DATA,
        "recommendation_reasoning": reason,
        "rule_flags": _collect_rule_flags_from_run(evaluation_run),
        "evaluation_run_id": evaluation_run.pk if evaluation_run else None,
        "prerequisite_eval_snapshot": None,
        "confidence": "ADVISOR_REVIEW",
        "warning_flags": ["Pending curriculum or data"],
        "candidate_summary": {},
        "input_fingerprint": fp,
        "context": context,
        "baseline_policy_version_id": None,
        "curriculum_version": "",
    }


def _evaluate_prerequisite_snapshot(*, student, codes: list[str], context=None) -> dict[str, Any] | None:
    if not codes:
        return None
    registered_codes = sorted(_canonical_course_code_set(getattr(context, "currently_registered_codes", frozenset()) or [])) if context else []
    simulation_overrides = None
    if context and registered_codes:
        simulation_overrides = {
            "override_attempts": _optimistic_registered_attempts(context),
            "currently_registered_codes": registered_codes,
        }
    _, evaluation = evaluate_student_profile(
        student=student,
        target_course_codes=codes,
        simulation_overrides=simulation_overrides,
        persist=False,
    )
    for result in evaluation.results:
        if result.rule_code == "prerequisite_coreg":
            return result.data_used or {}
    return None


def _apply_prerequisite_engine_results(
    *,
    included: list[dict],
    prereq_snapshot: dict[str, Any] | None,
) -> tuple[list[dict], list[dict]]:
    """Remove courses the prerequisite evaluator marks as blocking issues; record block reasons."""
    if not prereq_snapshot or not included:
        return included, []

    extra_blocked: list[dict] = []
    results = prereq_snapshot.get("candidate_course_results") or []
    blocked_codes = {
        row["course_code"]
        for row in results
        if row.get("blocking_issue") or row.get("prerequisite_status") == "BLOCKED"
    }
    cr_by_code = {row["course_code"]: row for row in results}
    if not blocked_codes:
        for row in included:
            cr = cr_by_code.get(row["course_code"])
            if cr:
                row["prerequisite_status_detail"] = cr.get("prerequisite_status")
                row["pairing_status"] = cr.get("pairing_status")
                if cr.get("same_semester_exception_used"):
                    row["same_semester_exception_used"] = True
                row["short_reason"] = (row.get("short_reason") or "") + " " + (cr.get("reasoning_text") or "")
        return included, []

    new_included = []
    for row in included:
        if row["course_code"] in blocked_codes:
            cr = cr_by_code.get(row["course_code"], {})
            extra_blocked.append(
                {
                    "course_code": row["course_code"],
                    "course_title": row["course_title"],
                    "block_reason_code": StudentProjectionExclusion.REASON_BLOCKED_PREREQUISITE,
                    "block_reason_text": cr.get("reasoning_text") or "Prerequisite/co-registration evaluation blocked this course in the final candidate set.",
                    "source_bucket": row.get("source_bucket", ""),
                }
            )
            continue
        cr = cr_by_code.get(row["course_code"])
        if cr:
            row["prerequisite_status_detail"] = cr.get("prerequisite_status")
            row["pairing_status"] = cr.get("pairing_status")
        new_included.append(row)

    return new_included, extra_blocked


def _derive_status(*, included, blocked, deferred, rule_flags, study_blocks) -> tuple[str, str]:
    if study_blocks and not included:
        return STATUS_BLOCKED, "ADVISOR_REVIEW"
    if not included:
        if any(_has_blocking_high_rule_flag(f) for f in rule_flags):
            return STATUS_BLOCKED, "ADVISOR_REVIEW"
        return STATUS_LIMITED, "ADVISOR_REVIEW"
    warn = bool(deferred) or any(f.get("severity") == "medium" for f in rule_flags)
    if warn:
        return STATUS_READY_WITH_WARNINGS, "STANDARD"
    return STATUS_READY, "STANDARD"


def generate_advisor_projection_batch(
    *,
    advisor,
    settings,
    target_term: str,
) -> dict[str, Any]:
    """
    Build projections for all students attached to the advisor. Returns summary only;
    persistence is handled by projection_services.generate_projection_run.
    """
    from .advising_profile_resolution import profile_is_valid_for_projection
    from .models import AdvisingStudentProfile

    cfg = config_from_settings(settings, target_term=target_term)
    students_all = list(
        AdvisingStudentProfile.objects.filter(advisor=advisor)
        .select_related("latest_transcript_artifact", "latest_import_batch")
        .order_by("student_name", "student_id")
    )
    students = [s for s in students_all if profile_is_valid_for_projection(s)[0]]
    payloads = []
    for student in students:
        engine_cfg = ProjectionEngineConfig(
            target_term=target_term,
            max_recommended_courses_per_student=cfg.max_recommended_courses_per_student,
            include_failed_repeats_first=cfg.include_failed_repeats_first,
            include_mixed_level_if_allowed=cfg.include_mixed_level_if_allowed,
        )
        payloads.append(generate_student_projection(student=student, settings=settings, engine_config=engine_cfg))
    return {
        "advisor_id": advisor.pk,
        "target_term": target_term,
        "student_count": len(students),
        "engine_config": config_to_dict(cfg),
        "payloads": payloads,
    }
