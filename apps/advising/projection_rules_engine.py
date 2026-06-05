"""
Rules-first course projection (v2).

Derives recommendations from canonical CurriculumPlanCourse rows (level_bucket, semester_in_level,
course_type_name, credit snapshot, prerequisite/corequisite snapshots), transcript evidence, and
current registration — not from legacy requirement_type / recommended_semester staging.

Helper functions and constants support :mod:`apps.advising.projection_engine_v2`.
The active ``generate_student_projection`` entry point calls :func:`projection_engine_v2.generate_projection_engine_v2`.
``generate_rules_first_projection`` remains as a deprecated alias.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from apps.catalog.models import Course

from apps.advising.evaluation_resolvers import (
    AdvisingEvaluationContext,
    CourseAttemptContext,
    _normalize_level,
    _next_level,
)
from apps.advising.models import CurriculumPlanCourse as CPC
from apps.advising.models import StudentProjectionItem, StudentProjectionExclusion
from apps.advising.course_equivalencies import canonicalize_advising_course_code
from apps.advising.projection_engine import (
    GRADE_POINTS,
    ProjectionEngineConfig,
    ProjectionStageContext,
    _decimal_or_none,
)

# --- Credit targets (spec; not legacy ProjectionSettings defaults) ---
TARGET_CREDITS_NORMAL = Decimal("18")
PROBATION_MAX_CREDITS = Decimal("12")
MIXING_HIGH_GPA_MAX_CREDITS = Decimal("15")
MIXING_HIGH_GPA_MAX_COURSES = 5
MIXING_LOW_GPA_MAX_CREDITS = Decimal("12")
MIXING_LOW_GPA_MAX_COURSES = 4
MIXING_GPA_THRESHOLD = Decimal("3.0")

REQUIRED_TYPES = frozenset(
    {
        CPC.COURSE_TYPE_NAME_UNIVERSITY,
        CPC.COURSE_TYPE_NAME_COLLEGE,
        CPC.COURSE_TYPE_NAME_DEPARTMENT,
    }
)
ELECTIVE_TYPES = frozenset(
    {
        CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
        CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
        CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II,
        CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_III,
    }
)


def max_elective_slots_for_normalized_level(level_key: str) -> int:
    """Policy cap on elective requirement slots for a normalized level (not raw plan row count)."""
    if level_key == "DIPLOMA":
        return 0
    if level_key == "DSY":
        return 1
    if level_key == "ADVANCED_DIPLOMA":
        return 1
    if level_key == "BACHELOR":
        return 2
    return 0


MODE_PROGRESSION = "PROGRESSION"
MODE_CURRENT_LEVEL_ONLY = "CURRENT_LEVEL_ONLY"
MODE_MIXING = "MIXING_ELIGIBLE"


def plan_level_key(pc: CPC) -> str:
    return _normalize_level(pc.level_bucket or "")


def row_entry_code(pc: CPC) -> str:
    return canonicalize_advising_course_code(pc.entry_code)


def _split_snapshot_codes(raw: str) -> list[str]:
    s = (raw or "").strip()
    if not s or s.upper() == "NONE":
        return []
    parts = re.split(r"\s+and\s+", s, flags=re.IGNORECASE)
    return [canonicalize_advising_course_code(p) for p in parts if p.strip()]


def resolve_course_for_row(pc: CPC) -> Course | None:
    if pc.course_id:
        return pc.course
    code = (pc.planned_course_code or "").strip().upper()
    if not code:
        return None
    return Course.objects.filter(code=code).first()


def row_sort_key(pc: CPC) -> tuple[Any, ...]:
    sem = 1 if (pc.semester_in_level or "") == CPC.SEMESTER_IN_LEVEL_1 else 2
    req_order = 0 if is_required_curriculum_row(pc) else 1
    return (sem, req_order, pc.display_order, pc.pk or 0)


def elective_bucket_key(pc: CPC) -> str | None:
    ct = (pc.course_type_name or "").strip()
    lk = plan_level_key(pc)
    # DFY (normalized "DIPLOMA"): no elective projection via buckets — plan electives are ignored here.
    if lk == "DIPLOMA":
        return None
    if ct == CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE and lk == "DSY":
        return "DSY_UE"
    if ct == CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_I and lk == "ADVANCED_DIPLOMA":
        return "ADV_DE1"
    if ct == CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II and lk == "BACHELOR" and pc.semester_in_level == CPC.SEMESTER_IN_LEVEL_1:
        return "BACH_DE2"
    if ct == CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_III and lk == "BACHELOR" and pc.semester_in_level == CPC.SEMESTER_IN_LEVEL_2:
        return "BACH_DE3"
    # Transitional: legacy fixtures mark electives only via requirement_type when course_type_name is blank.
    if pc.requirement_type == CPC.REQUIREMENT_ELECTIVE:
        if lk == "DSY":
            return "DSY_UE"
        if lk == "ADVANCED_DIPLOMA":
            return "ADV_DE1"
        if lk == "BACHELOR":
            if pc.semester_in_level == CPC.SEMESTER_IN_LEVEL_1:
                return "BACH_DE2"
            if pc.semester_in_level == CPC.SEMESTER_IN_LEVEL_2:
                return "BACH_DE3"
    return None


def is_elective_bucket_row(pc: CPC) -> bool:
    return elective_bucket_key(pc) is not None


def is_required_curriculum_row(pc: CPC) -> bool:
    """Required vs elective-option rows using course_type_name; blanks treated as required (fixtures omit types)."""
    if elective_bucket_key(pc):
        return False
    ct = (pc.course_type_name or "").strip()
    if ct in ELECTIVE_TYPES:
        return False
    return ct in REQUIRED_TYPES or ct == ""


def row_credits(pc: CPC) -> Decimal:
    ch = pc.board_credit_hours
    if ch is not None:
        return Decimal(int(ch))
    co = resolve_course_for_row(pc)
    if co and co.credit_hours is not None:
        return Decimal(int(co.credit_hours))
    return Decimal("3")


def row_satisfied(
    pc: CPC,
    *,
    passed_codes: set[str],
    registered_codes: set[str],
) -> bool:
    code = row_entry_code(pc)
    if code in registered_codes:
        return True
    if code in passed_codes:
        return True
    return False


def build_semester_stage_context(context: AdvisingEvaluationContext) -> ProjectionStageContext:
    """Stage = semester ordinal within level (1=SEM1, 2=SEM2); no recommended_semester parsing."""
    current_level_key = context.current_level_key or ""
    rows = [
        pc
        for pc in (context.curriculum_courses or [])
        if pc.active and _normalize_level(pc.level_bucket or "") == current_level_key
    ]
    rows.sort(key=row_sort_key)
    stage_by_pk: dict[int, int] = {}
    for pc in rows:
        stage_by_pk[pc.pk] = 1 if pc.semester_in_level == CPC.SEMESTER_IN_LEVEL_1 else 2
    stage_by_code: dict[str, int] = {}
    for pc in rows:
        sc = stage_by_pk.get(pc.pk)
        if sc is not None:
            c = row_entry_code(pc)
            if c:
                stage_by_code[c] = sc
    reg = set(context.currently_registered_codes or [])
    attempted = [
        stage_by_code[c]
        for c in reg
        if c in stage_by_code
    ]
    current_stage = max(attempted) if attempted else (min(stage_by_pk.values()) if stage_by_pk else None)
    return ProjectionStageContext(
        current_stage=current_stage,
        stage_by_plan_course_id=stage_by_pk,
        stage_by_course_code=stage_by_code,
        source="semester_in_level",
    )


def optimistic_level_gpa(
    *,
    context: AdvisingEvaluationContext,
    current_level_key: str,
    passed_codes: set[str],
    registered_codes: set[str],
) -> tuple[Decimal | None, Decimal, Decimal, list[str]]:
    """
    Level GPA = weighted by credits using transcript grade points for passed current-level courses
    and A=4.0 for registered current-level courses not yet passed.
    """
    quality = Decimal("0")
    credits = Decimal("0")
    reg_used: list[str] = []
    pcs = [
        pc
        for pc in (context.curriculum_courses or [])
        if pc.active and _normalize_level(pc.level_bucket or "") == current_level_key
    ]
    level_codes = {row_entry_code(pc) for pc in pcs if row_entry_code(pc)}
    latest = context.latest_attempt_by_course or {}
    for code in sorted(level_codes):
        if code not in passed_codes and code not in registered_codes:
            continue
        cred = row_credits(next((p for p in pcs if row_entry_code(p) == code), pcs[0])) if pcs else Decimal("3")
        for pc in pcs:
            if row_entry_code(pc) == code:
                cred = row_credits(pc)
                break
        att = latest.get(code)
        if code in passed_codes and att and att.passed:
            pts = _decimal_or_none(getattr(att, "points", None))
            if pts is None:
                pts = GRADE_POINTS.get((att.grade or "").strip().upper(), Decimal("0"))
            quality += pts * cred
            credits += cred
        elif code in registered_codes and code not in passed_codes:
            quality += Decimal("4.0") * cred
            credits += cred
            reg_used.append(code)
    gpa = (quality / credits).quantize(Decimal("0.01")) if credits > 0 else None
    return gpa, quality, credits, reg_used


def bucket_rows_for_level(rows: list[CPC], bucket_key: str) -> list[CPC]:
    return [pc for pc in rows if elective_bucket_key(pc) == bucket_key]


def _elective_distinct_bucket_keys(rows: list[CPC]) -> list[str]:
    return sorted({bk for pc in rows if (bk := elective_bucket_key(pc))})


def _elective_slot_plan_summary(
    rows: list[CPC],
    *,
    passed_codes: set[str],
    registered_codes: set[str],
) -> tuple[int, int, int, list[str]]:
    """
    Elective obligations by policy slot count (capped), not one obligation per plan row.

    Returns (total_policy_slots, filled_capped, remaining_elective_slots, unconsumed_bucket_keys).
    ``unconsumed_bucket_keys`` lists up to ``remaining_elective_slots`` unsatisfied buckets in plan order.
    """
    if not rows:
        return 0, 0, 0, []
    level_key = plan_level_key(rows[0])
    cap = max_elective_slots_for_normalized_level(level_key)
    distinct = _elective_distinct_bucket_keys(rows)
    if cap == 0 or not distinct:
        return 0, 0, 0, []
    total_slots = min(cap, len(distinct))
    filled_count = sum(
        1
        for bk in distinct
        if any(
            row_satisfied(p, passed_codes=passed_codes, registered_codes=registered_codes)
            for p in bucket_rows_for_level(rows, bk)
        )
    )
    filled_capped = min(filled_count, total_slots)
    remaining = total_slots - filled_capped
    unsat = [
        bk
        for bk in distinct
        if not any(
            row_satisfied(p, passed_codes=passed_codes, registered_codes=registered_codes)
            for p in bucket_rows_for_level(rows, bk)
        )
    ]
    unconsumed = unsat[:remaining] if remaining > 0 else []
    return total_slots, filled_capped, remaining, unconsumed


def unconsumed_buckets(
    rows: list[CPC],
    *,
    passed_codes: set[str],
    registered_codes: set[str],
) -> list[str]:
    _, _, _, unconsumed = _elective_slot_plan_summary(
        rows, passed_codes=passed_codes, registered_codes=registered_codes
    )
    return unconsumed


def remaining_obligation_count(
    rows: list[CPC],
    *,
    passed_codes: set[str],
    registered_codes: set[str],
) -> int:
    required_n = 0
    for pc in sorted(rows, key=row_sort_key):
        if not pc.active or not pc.available_for_next_projection_cycle:
            continue
        if elective_bucket_key(pc):
            continue
        if is_required_curriculum_row(pc):
            if not row_satisfied(pc, passed_codes=passed_codes, registered_codes=registered_codes):
                required_n += 1
    _, _, elec_remaining, _ = _elective_slot_plan_summary(
        rows, passed_codes=passed_codes, registered_codes=registered_codes
    )
    return required_n + elec_remaining


def determine_mode(obligations: int) -> str:
    if obligations == 0:
        return MODE_PROGRESSION
    if obligations >= 4:
        return MODE_CURRENT_LEVEL_ONLY
    return MODE_MIXING


def cap_params(
    *,
    mode: str,
    probation: bool,
    level_gpa: Decimal | None,
) -> tuple[Decimal, int]:
    """Returns (max_credits, max_courses)."""
    if probation:
        return PROBATION_MAX_CREDITS, 99
    if mode == MODE_MIXING:
        high = level_gpa is not None and level_gpa >= MIXING_GPA_THRESHOLD
        if high:
            return MIXING_HIGH_GPA_MAX_CREDITS, MIXING_HIGH_GPA_MAX_COURSES
        return MIXING_LOW_GPA_MAX_CREDITS, MIXING_LOW_GPA_MAX_COURSES
    return TARGET_CREDITS_NORMAL, 6


def projection_mode_public(mode: str) -> str:
    """UI / API: ``current_level_only`` | ``mixing`` | ``progression``."""
    if mode == MODE_PROGRESSION:
        return "progression"
    if mode == MODE_MIXING:
        return "mixing"
    return "current_level_only"


def count_predicted_by_projection_category(included: list[dict[str, Any]]) -> tuple[int, int]:
    """Count predicted rows at current level vs next level (mixing/progression)."""
    cur = 0
    nxt = 0
    for row in included:
        cat = (row.get("projection_category") or "").strip()
        if cat.startswith("current_level"):
            cur += 1
        elif "next_level" in cat:
            nxt += 1
    return cur, nxt


def build_mixing_decision_metadata(
    *,
    mode: str,
    obligations_before: int,
    included_predictions: list[dict[str, Any]],
    displayed_level_gpa: Decimal | None,
    optimistic_level_gpa: Decimal | None,
    mixing_threshold: Decimal,
    max_credits: Decimal,
    max_courses: int,
    registered_codes_for_optimistic_gpa: list[str],
    probation: bool,
) -> dict[str, Any]:
    """
    Read-only explanation of mode, caps, and GPA sources for advisor UI and preflight.
    Does not change engine behaviour.
    """
    cur_n, next_n = count_predicted_by_projection_category(included_predictions)
    reg_list = sorted(registered_codes_for_optimistic_gpa)
    uses_reg_as_a = bool(reg_list)

    if probation:
        cap_reason = "probation"
        explanation = (
            f"Probation advisory cap applies: up to {PROBATION_MAX_CREDITS} credits for this projection cycle "
            "(mixing course-count rules are not applied)."
        )
    elif mode == MODE_CURRENT_LEVEL_ONLY:
        cap_reason = "current_level_focus"
        explanation = (
            f"Current level only: at least four current-level obligations remain "
            f"({obligations_before} before projection). Next-level courses are not mixed in. "
            f"Normal term target: up to {max_courses} courses / {max_credits} credits."
        )
    elif mode == MODE_PROGRESSION:
        cap_reason = "progression"
        explanation = (
            "Progression: no required current-level obligations remain after accounting for passed and "
            f"registered courses. Next-level recommendations use the normal term target "
            f"(up to {max_courses} courses / {max_credits} credits)."
        )
    else:
        # MODE_MIXING
        high = optimistic_level_gpa is not None and optimistic_level_gpa >= mixing_threshold
        cap_reason = "mixing_high_gpa_band" if high else "mixing_low_gpa_band"
        if high:
            explanation = (
                f"Level mixing: fewer than four current-level obligations remain ({obligations_before} before projection). "
                f"Optimistic Level GPA (current-level passed grades plus registered courses counted as A) is "
                f"{optimistic_level_gpa}, which meets the ≥{mixing_threshold} threshold. "
                f"Mixing cap: up to {MIXING_HIGH_GPA_MAX_COURSES} courses / {MIXING_HIGH_GPA_MAX_CREDITS} credits."
            )
        else:
            og = optimistic_level_gpa if optimistic_level_gpa is not None else "n/a"
            explanation = (
                f"Level mixing: fewer than four current-level obligations remain ({obligations_before} before projection). "
                f"Optimistic Level GPA is {og}, below {mixing_threshold}, so the conservative mixing cap applies: "
                f"up to {MIXING_LOW_GPA_MAX_COURSES} courses / {MIXING_LOW_GPA_MAX_CREDITS} credits."
            )
        if displayed_level_gpa is not None and optimistic_level_gpa is not None:
            if displayed_level_gpa != optimistic_level_gpa:
                explanation += (
                    f" Displayed Level GPA on the profile is {displayed_level_gpa}; optimistic GPA can differ because "
                    "registered current-level courses are assumed to earn A (4.0) quality points for this calculation."
                )
        elif uses_reg_as_a:
            explanation += " Registered courses included in optimistic GPA: " + ", ".join(reg_list) + "."

    return {
        "projection_mode": projection_mode_public(mode),
        "rules_engine_mode": mode,
        "current_level_remaining_obligations_before_projection": obligations_before,
        "current_level_projected_count": cur_n,
        "next_level_projected_count": next_n,
        "displayed_level_gpa": str(displayed_level_gpa) if displayed_level_gpa is not None else None,
        "optimistic_level_gpa_for_mixing": str(optimistic_level_gpa) if optimistic_level_gpa is not None else None,
        "mixing_gpa_threshold": str(mixing_threshold),
        "course_count_cap": max_courses,
        "credit_cap": str(max_credits),
        "cap_reason": cap_reason,
        "current_registered_assumed_passed": uses_reg_as_a,
        "registered_courses_used_for_optimistic_gpa": reg_list,
        "cap_explanation": explanation,
    }


def prerequisites_satisfied_from_snapshot(
    pc: CPC,
    satisfied: set[str],
) -> tuple[bool, list[str]]:
    """Snapshot prerequisite_code only (canonical workbook tokens)."""
    need = _split_snapshot_codes(pc.prerequisite_code or "")
    missing = [c for c in need if c not in satisfied]
    return (not missing), missing


def build_advisor_reason_tags(
    *,
    cand: dict[str, Any],
    mode: str,
    probation: bool,
    same_semester_used: bool,
    prereq_ok: bool,
) -> list[str]:
    """Structured advisor-facing tags (UI may read from payload metadata / JSON)."""
    tags: list[str] = []
    tag = cand.get("reason_tag") or ""
    if tag == "current_level_required_remaining":
        tags.extend(["current_level_required", "current_level_remaining_obligation"])
    elif tag == "current_level_elective_bucket_remaining":
        tags.extend(["current_level_elective", "elective_slot_remaining"])
    elif tag == "mixing_next_level_after_current_obligations":
        tags.append("mixing_next_level")
    elif tag == "normal_progression_next_level":
        tags.append("progression_next_level")

    if mode == MODE_MIXING:
        tags.append("mixing_credit_cap")
    elif not probation:
        tags.append("normal_credit_target")
    if probation:
        tags.append("probation_credit_cap")

    if same_semester_used:
        tags.append("corequisite_allowed")
    elif prereq_ok:
        tags.append("prerequisite_satisfied")

    return list(dict.fromkeys(tags))


def prerequisites_relaxed_for_ordered_row(
    pc: CPC,
    *,
    satisfied_base: set[str],
    future_ordered_codes: set[str],
    policy_flags: dict[str, Any],
) -> tuple[bool, list[str], bool]:
    """
    Prerequisites from snapshot; a code that appears later in the same projection list may satisfy
    a corequisite link (snapshot corequisite_code) or policy same-semester exception.
    """
    need = _split_snapshot_codes(pc.prerequisite_code or "")
    if not need:
        return True, [], False
    coreq_set = set(_split_snapshot_codes(pc.corequisite_code or ""))
    same_sem_allowed = bool(policy_flags.get("same_semester_exception_allowed"))
    missing: list[str] = []
    same_semester_used = False
    for c in need:
        if c in satisfied_base:
            continue
        if c in future_ordered_codes and (c in coreq_set or same_sem_allowed):
            same_semester_used = True
            continue
        missing.append(c)
    return (not missing), sorted(missing), same_semester_used


def generate_rules_first_projection(
    *,
    student,
    settings,
    cfg: ProjectionEngineConfig,
    context: AdvisingEvaluationContext,
    evaluation_run,
    items_snapshot,
    projection_items_snapshot,
) -> dict[str, Any]:
    """Deprecated: active flow uses ``projection_engine_v2.generate_projection_engine_v2``."""
    from warnings import warn

    from apps.advising.projection_engine_v2 import generate_projection_engine_v2

    warn(
        "generate_rules_first_projection is deprecated; use projection_engine_v2.generate_projection_engine_v2",
        DeprecationWarning,
        stacklevel=2,
    )
    return generate_projection_engine_v2(
        student=student,
        settings=settings,
        cfg=cfg,
        context=context,
        evaluation_run=evaluation_run,
        items_snapshot=items_snapshot,
        projection_items_snapshot=projection_items_snapshot,
    )


