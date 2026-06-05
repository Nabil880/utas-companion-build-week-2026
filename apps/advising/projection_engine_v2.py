"""
Advising Projection Engine v2.

CurriculumPlanCourse is the sole academic source of truth (course_type_name, snapshots, level placement).
Legacy requirement_type / Support / Specialization / Foundation labels do not drive logic.

Active generation uses ``generate_projection_engine_v2`` from ``projection_engine.generate_student_projection``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from apps.catalog.models import Course

from apps.advising.course_equivalencies import canonicalize_advising_course_code
from apps.advising.evaluation_resolvers import AdvisingEvaluationContext, _normalize_level
from apps.advising.models import CurriculumPlanCourse as CPC
from apps.advising.models import StudentProjectionItem, StudentProjectionExclusion
from apps.advising.policy_registry import DEFAULT_POLICY_PACK_CODE
from apps.advising.policy_services import get_active_policy_version
from apps.advising.projection_engine import (
    GRADE_POINTS,
    ElectiveSlotContext,
    ProjectionEngineConfig,
    ProjectionStageContext,
    ProjectedLevelGpaContext,
    ResolvedCurrentLevelCourseState,
    _decimal,
    _decimal_or_none,
    _finalize_student_payload,
    _group_attempts,
    _load_prerequisite_policy_flags,
    _optimistic_registered_credit_sources,
    _rule_item_dict,
    canonical_projection_course_code,
    history_passed_course_codes_from_attempts,
)
from apps.advising.projection_engine import _evaluate_prerequisite_snapshot

from apps.advising.curriculum_course_type_integrity import collect_curriculum_course_type_issues
from apps.advising.projection_course_labels import (
    normalized_official_course_type_name_strict,
    plan_course_row_is_elective_for_projection,
)

from apps.advising.projection_rules_engine import (
    MODE_MIXING,
    MODE_CURRENT_LEVEL_ONLY,
    MODE_PROGRESSION,
    MIXING_GPA_THRESHOLD,
    TARGET_CREDITS_NORMAL,
    PROBATION_MAX_CREDITS,
    MIXING_HIGH_GPA_MAX_CREDITS,
    MIXING_LOW_GPA_MAX_CREDITS,
    MIXING_HIGH_GPA_MAX_COURSES,
    MIXING_LOW_GPA_MAX_COURSES,
    determine_mode,
    cap_params,
    plan_level_key,
    resolve_course_for_row,
    row_entry_code,
    row_credits,
    row_satisfied,
    optimistic_level_gpa,
    build_advisor_reason_tags,
    build_mixing_decision_metadata,
    prerequisites_relaxed_for_ordered_row,
    max_elective_slots_for_normalized_level,
    ELECTIVE_TYPES,
    REQUIRED_TYPES,
)


def elective_bucket_key_v2(pc: CPC) -> str | None:
    """Official Course Type Name only — invalid/blank types do not match elective buckets."""
    ct = normalized_official_course_type_name_strict(pc)
    if ct is None:
        return None
    lk = plan_level_key(pc)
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
    return None


def is_required_curriculum_row_v2(pc: CPC) -> bool:
    if elective_bucket_key_v2(pc):
        return False
    if plan_course_row_is_elective_for_projection(pc):
        return False
    ct = normalized_official_course_type_name_strict(pc)
    if ct is None:
        return False
    if ct in ELECTIVE_TYPES:
        return False
    return ct in REQUIRED_TYPES


def row_sort_key_v2(pc: CPC) -> tuple[Any, ...]:
    sem = 1 if (pc.semester_in_level or "") == CPC.SEMESTER_IN_LEVEL_1 else 2
    req_order = 0 if is_required_curriculum_row_v2(pc) else 1
    return (sem, req_order, pc.display_order, pc.pk or 0)


def bucket_rows_for_level_v2(rows: list[CPC], bucket_key: str) -> list[CPC]:
    return [pc for pc in rows if elective_bucket_key_v2(pc) == bucket_key]


def _elective_distinct_bucket_keys_v2(rows: list[CPC]) -> list[str]:
    return sorted({bk for pc in rows if (bk := elective_bucket_key_v2(pc))})


def _elective_slot_plan_summary_v2(
    rows: list[CPC],
    *,
    passed_codes: set[str],
    registered_codes: set[str],
) -> tuple[int, int, int, list[str]]:
    if not rows:
        return 0, 0, 0, []
    level_key = plan_level_key(rows[0])
    cap = max_elective_slots_for_normalized_level(level_key)
    distinct = _elective_distinct_bucket_keys_v2(rows)
    if cap == 0 or not distinct:
        return 0, 0, 0, []
    total_slots = min(cap, len(distinct))
    filled_count = sum(
        1
        for bk in distinct
        if any(
            row_satisfied(p, passed_codes=passed_codes, registered_codes=registered_codes)
            for p in bucket_rows_for_level_v2(rows, bk)
        )
    )
    filled_capped = min(filled_count, total_slots)
    remaining = total_slots - filled_capped
    unsat = [
        bk
        for bk in distinct
        if not any(
            row_satisfied(p, passed_codes=passed_codes, registered_codes=registered_codes)
            for p in bucket_rows_for_level_v2(rows, bk)
        )
    ]
    unconsumed = unsat[:remaining] if remaining > 0 else []
    return total_slots, filled_capped, remaining, unconsumed


def unconsumed_buckets_v2(
    rows: list[CPC],
    *,
    passed_codes: set[str],
    registered_codes: set[str],
) -> list[str]:
    _, _, _, unconsumed = _elective_slot_plan_summary_v2(
        rows, passed_codes=passed_codes, registered_codes=registered_codes
    )
    return unconsumed


def remaining_obligation_count_v2(
    rows: list[CPC],
    *,
    passed_codes: set[str],
    registered_codes: set[str],
) -> int:
    required_n = 0
    for pc in sorted(rows, key=row_sort_key_v2):
        if not pc.active or not pc.available_for_next_projection_cycle:
            continue
        if elective_bucket_key_v2(pc):
            continue
        if is_required_curriculum_row_v2(pc):
            if not row_satisfied(pc, passed_codes=passed_codes, registered_codes=registered_codes):
                required_n += 1
    _, _, elec_remaining, _ = _elective_slot_plan_summary_v2(
        rows, passed_codes=passed_codes, registered_codes=registered_codes
    )
    return required_n + elec_remaining


def build_semester_stage_context_v2(context: AdvisingEvaluationContext) -> ProjectionStageContext:
    current_level_key = context.current_level_key or ""
    rows = [
        pc
        for pc in (context.curriculum_courses or [])
        if pc.active and _normalize_level(pc.level_bucket or "") == current_level_key
    ]
    rows.sort(key=row_sort_key_v2)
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
    attempted = [stage_by_code[c] for c in reg if c in stage_by_code]
    current_stage = max(attempted) if attempted else (min(stage_by_pk.values()) if stage_by_pk else None)
    return ProjectionStageContext(
        current_stage=current_stage,
        stage_by_plan_course_id=stage_by_pk,
        stage_by_course_code=stage_by_code,
        source="semester_in_level_v2",
    )


def _prerequisite_block_reason_text(
    missing: list[str],
    *,
    history_passed_codes: set[str],
    registered_codes: set[str],
) -> str:
    missing_txt = ", ".join(missing) if missing else ""
    base = f"Prerequisite not satisfied: {missing_txt}" if missing_txt else "Prerequisite not satisfied."
    details: list[str] = []
    for m in missing:
        if m not in history_passed_codes and m not in registered_codes:
            details.append(f"No passed transcript attempt found for {m} or approved equivalents.")
    if not details:
        return base
    return base + " " + " ".join(details)


def _projection_category_for_row(*, reason_tag: str, pc: CPC, mode: str) -> str:
    is_el = bool(elective_bucket_key_v2(pc))
    if reason_tag == "current_level_required_remaining":
        return "current_level_required"
    if reason_tag == "current_level_elective_bucket_remaining":
        return "current_level_elective"
    if reason_tag == "mixing_next_level_after_current_obligations":
        return "mixing_next_level_elective" if is_el else "mixing_next_level_required"
    if reason_tag == "normal_progression_next_level":
        return "progression_next_level_elective" if is_el else "progression_next_level_required"
    return "unknown"


def generate_projection_engine_v2(
    *,
    student,
    settings,
    cfg: ProjectionEngineConfig,
    context: AdvisingEvaluationContext,
    evaluation_run,
    items_snapshot,
    projection_items_snapshot,
) -> dict[str, Any]:
    """
    Projection Engine v2 — build deterministic recommendations from ``CurriculumPlanCourse`` rows.

    Called from ``projection_engine.generate_student_projection`` (active advisor generation path).
    """
    from apps.advising.projection_engine import _pending_payload

    policy_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
    english = _rule_item_dict(items_snapshot, "english_requirement")
    study_duration = _rule_item_dict(items_snapshot, "study_duration")
    probation_item = _rule_item_dict(items_snapshot, "probation_undertaking")

    if not context.curriculum_plan:
        return _pending_payload(
            student=student,
            cfg=cfg,
            reason="No active curriculum plan for this specialization.",
            evaluation_run=evaluation_run,
            context=context,
            settings=settings,
        )

    if not student.latest_transcript_artifact_id:
        return _pending_payload(
            student=student,
            cfg=cfg,
            reason="No transcript artifact imported.",
            evaluation_run=evaluation_run,
            context=context,
            settings=settings,
        )

    curriculum_courses = list(context.curriculum_courses or [])
    plan_only_curriculum_rows = sum(1 for pc in curriculum_courses if not pc.course_id)
    curriculum_integrity_messages = collect_curriculum_course_type_issues(curriculum_courses)

    latest_attempt_by_course = {
        canonicalize_advising_course_code(k): v for k, v in (context.latest_attempt_by_course or {}).items()
    }
    passed_codes = {code for code, attempt in latest_attempt_by_course.items() if attempt.passed}
    registered_codes = set(context.currently_registered_codes or [])

    attempts_by_course = _group_attempts(context.course_attempts)
    policy_flags = _load_prerequisite_policy_flags()

    current_level_key = context.current_level_key or ""
    next_level_key = context.next_level_key or ""

    stage_context = build_semester_stage_context_v2(context)

    level_rows = [
        pc
        for pc in curriculum_courses
        if pc.active and _normalize_level(pc.level_bucket or "") == current_level_key
    ]
    next_level_rows = [
        pc
        for pc in curriculum_courses
        if pc.active and next_level_key and _normalize_level(pc.level_bucket or "") == next_level_key
    ]

    obligations = remaining_obligation_count_v2(
        level_rows,
        passed_codes=passed_codes,
        registered_codes=registered_codes,
    )
    mode = determine_mode(obligations)

    opt_gpa, qpts, gcredits, reg_codes_used = optimistic_level_gpa(
        context=context,
        current_level_key=current_level_key,
        passed_codes=passed_codes,
        registered_codes=registered_codes,
    )

    probation_warn = probation_item is not None and getattr(probation_item, "status", None) == "WARN"
    probation = bool(getattr(student, "is_on_probation", False)) or probation_warn

    max_credits, max_courses_hard = cap_params(mode=mode, probation=probation, level_gpa=opt_gpa)

    optimistic_passed = set(passed_codes) | set(registered_codes)
    history_passed_codes = history_passed_course_codes_from_attempts(context.course_attempts)

    blocked: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    included: list[dict[str, Any]] = []

    def add_blocked_course(
        course: Course | None,
        code: str,
        title: str,
        reason_code: str,
        reason_text: str,
        bucket: str = "",
        *,
        advisor_reason_tags: list[str] | None = None,
    ):
        row: dict[str, Any] = {
            "course_code": code,
            "course_title": title,
            "block_reason_code": reason_code,
            "block_reason_text": reason_text,
            "source_bucket": bucket,
        }
        if advisor_reason_tags:
            row["advisor_reason_tags"] = advisor_reason_tags
        blocked.append(row)

    satisfied_base = set(optimistic_passed) | set(history_passed_codes)

    def bucket_is_consumed(bk: str) -> bool:
        br = bucket_rows_for_level_v2(level_rows, bk)
        return any(row_satisfied(p, passed_codes=passed_codes, registered_codes=registered_codes) for p in br)

    def append_current_level_queue(out: list[dict[str, Any]], *, mixing_next: bool) -> None:
        _, _, _, allowed_bks = _elective_slot_plan_summary_v2(
            level_rows, passed_codes=passed_codes, registered_codes=registered_codes
        )
        allowed_elective = frozenset(allowed_bks)
        elective_once: set[str] = set()
        for pc in sorted(level_rows, key=row_sort_key_v2):
            if not pc.active:
                continue
            if not pc.available_for_next_projection_cycle:
                continue
            co = resolve_course_for_row(pc)
            if co is None:
                continue
            code = canonical_projection_course_code(co.code)
            if code in optimistic_passed:
                continue
            bk = elective_bucket_key_v2(pc)
            if bk:
                if bk not in allowed_elective:
                    continue
                if bucket_is_consumed(bk):
                    continue
                if bk in elective_once:
                    continue
                elective_once.add(bk)
                src = StudentProjectionItem.SOURCE_SUPPORT_ELECTIVE
                tag = "current_level_elective_bucket_remaining"
            elif is_required_curriculum_row_v2(pc):
                if row_satisfied(pc, passed_codes=passed_codes, registered_codes=registered_codes):
                    continue
                src = StudentProjectionItem.SOURCE_CURRICULUM_DUE
                tag = "current_level_required_remaining"
            else:
                continue
            out.append(
                {
                    "pc": pc,
                    "course": co,
                    "source_bucket": src,
                    "reason_code": StudentProjectionItem.REASON_CURRICULUM_DUE_NOW,
                    "reason_tag": tag,
                    "priority": (0 if bk is None else 1, row_sort_key_v2(pc)),
                    "mixing_next": mixing_next,
                }
            )

    def append_next_level_queue(out: list[dict[str, Any]], *, mixing_next: bool) -> None:
        if not next_level_key:
            return
        _, _, _, next_allowed_bks = _elective_slot_plan_summary_v2(
            next_level_rows, passed_codes=passed_codes, registered_codes=registered_codes
        )
        next_allowed_elective = frozenset(next_allowed_bks)
        next_elective_once: set[str] = set()
        for pc in sorted(next_level_rows, key=row_sort_key_v2):
            if not pc.active:
                continue
            if not pc.available_for_next_projection_cycle:
                continue
            co = resolve_course_for_row(pc)
            if co is None:
                continue
            code = canonical_projection_course_code(co.code)
            if code in optimistic_passed:
                continue
            bk = elective_bucket_key_v2(pc)
            if bk:
                if bk not in next_allowed_elective:
                    continue
                br = bucket_rows_for_level_v2(next_level_rows, bk)
                if any(row_satisfied(p, passed_codes=passed_codes, registered_codes=registered_codes) for p in br):
                    continue
                if bk in next_elective_once:
                    continue
                next_elective_once.add(bk)
            elif is_required_curriculum_row_v2(pc):
                if row_satisfied(pc, passed_codes=passed_codes, registered_codes=registered_codes):
                    continue
            else:
                continue
            tag = "mixing_next_level_after_current_obligations" if mixing_next else "normal_progression_next_level"
            out.append(
                {
                    "pc": pc,
                    "course": co,
                    "source_bucket": StudentProjectionItem.SOURCE_NEXT_LEVEL,
                    "reason_code": StudentProjectionItem.REASON_NEXT_LEVEL_ALLOWED,
                    "reason_tag": tag,
                    "priority": (2, row_sort_key_v2(pc)),
                    "mixing_next": mixing_next,
                }
            )

    ordered: list[dict[str, Any]] = []
    if mode == MODE_CURRENT_LEVEL_ONLY:
        append_current_level_queue(ordered, mixing_next=False)
    elif mode == MODE_MIXING:
        append_current_level_queue(ordered, mixing_next=True)
        append_next_level_queue(ordered, mixing_next=True)
    else:
        append_next_level_queue(ordered, mixing_next=False)

    ordered.sort(key=lambda x: x["priority"])

    ordered_codes = [canonical_projection_course_code(c["course"].code) for c in ordered]

    total_cr = Decimal("0")
    n_courses = 0

    for i, cand in enumerate(ordered):
        if max_courses_hard < 90 and n_courses >= max_courses_hard:
            add_blocked_course(
                cand["course"],
                cand["course"].code,
                cand["course"].title,
                StudentProjectionExclusion.REASON_CREDIT_LIMIT_REACHED,
                "Course count cap reached for current projection mode.",
                cand["source_bucket"],
                advisor_reason_tags=["skipped_credit_cap"],
            )
            continue
        co = cand["course"]
        pc = cand["pc"]
        code = canonical_projection_course_code(co.code)
        cred = row_credits(pc)

        future_set = set(ordered_codes[i + 1 :])
        prereq_ok, missing, same_sem_used = prerequisites_relaxed_for_ordered_row(
            pc,
            satisfied_base=satisfied_base,
            future_ordered_codes=future_set,
            policy_flags=policy_flags,
        )
        if not prereq_ok:
            reason_txt = _prerequisite_block_reason_text(
                missing,
                history_passed_codes=history_passed_codes,
                registered_codes=registered_codes,
            )
            add_blocked_course(
                co,
                co.code,
                co.title,
                StudentProjectionExclusion.REASON_BLOCKED_PREREQUISITE,
                reason_txt,
                cand["source_bucket"],
                advisor_reason_tags=["deferred_prerequisite"],
            )
            continue

        if total_cr + cred > max_credits:
            defer_tags = ["skipped_credit_cap"]
            if mode == MODE_MIXING:
                defer_tags.append("mixing_credit_cap")
            elif probation:
                defer_tags.append("probation_credit_cap")
            else:
                defer_tags.append("normal_credit_target")
            deferred.append(
                {
                    "course_code": co.code,
                    "course_title": co.title,
                    "block_reason_code": StudentProjectionExclusion.REASON_CREDIT_LIMIT_REACHED,
                    "block_reason_text": f"Would exceed cap {max_credits} credits.",
                    "advisor_reason_tags": list(dict.fromkeys(defer_tags)),
                }
            )
            continue

        out_reason_code = cand["reason_code"]
        if cand["reason_tag"] == "current_level_required_remaining":
            att = latest_attempt_by_course.get(code)
            if att and not getattr(att, "passed", False) and code not in registered_codes:
                out_reason_code = StudentProjectionItem.REASON_FAILED_REQUIRED_RETAKE

        advisor_tags = build_advisor_reason_tags(
            cand=cand,
            mode=mode,
            probation=probation,
            same_semester_used=same_sem_used,
            prereq_ok=prereq_ok,
        )
        predicted_row = {
            "course_code": code,
            "course_title": co.title,
            "course_type_name": (pc.course_type_name or "").strip(),
            "curriculum_level": pc.level_bucket,
            "semester_in_level": pc.semester_in_level or "",
            "recommended_semester": pc.recommended_semester or "",
            "recommendation_priority": len(included) + 1,
            "recommendation_category": "projection_engine_v2",
            "projection_category": _projection_category_for_row(
                reason_tag=cand["reason_tag"], pc=pc, mode=mode
            ),
            "prerequisite_status": "satisfied_with_exception" if same_sem_used else "satisfied",
            "same_semester_exception_used": same_sem_used,
            "level_mixing_used": mode == MODE_MIXING and cand.get("reason_tag", "").startswith("mixing_next"),
            "offering_status": "not_applicable",
            "advisory_tags": [],
            "advisor_reason_tags": advisor_tags,
            "short_reason": cand["reason_tag"],
            "source_bucket": cand["source_bucket"],
            "reason_code": out_reason_code,
            "reason_text": cand["reason_tag"],
            "credits": str(cred),
            "warning_codes": [],
            "course_state": "next_semester",
            "projection_mode": mode,
            "metadata_projection_engine_v2": True,
        }
        included.append(predicted_row)
        satisfied_base.add(code)
        total_cr += cred
        n_courses += 1

    for pc in curriculum_courses:
        if normalized_official_course_type_name_strict(pc) is not None:
            continue
        if not pc.active:
            continue
        co = resolve_course_for_row(pc)
        code = row_entry_code(pc)
        title = (co.title if co else "") or pc.entry_title
        raw = (pc.course_type_name or "").strip()
        msg = (
            f"Blank curriculum course type for {code}: repair the active curriculum plan."
            if not raw
            else f"Invalid curriculum course type for {code}: {raw}. Please repair the active curriculum plan."
        )
        add_blocked_course(
            co,
            code,
            title,
            StudentProjectionExclusion.REASON_INVALID_CURRICULUM_COURSE_TYPE,
            msg,
            "",
            advisor_reason_tags=["invalid_curriculum_course_type"],
        )

    displayed_level_gpa = _decimal_or_none(getattr(student, "level_gpa", None))
    mixing_decision = build_mixing_decision_metadata(
        mode=mode,
        obligations_before=obligations,
        included_predictions=included,
        displayed_level_gpa=displayed_level_gpa,
        optimistic_level_gpa=opt_gpa,
        mixing_threshold=MIXING_GPA_THRESHOLD,
        max_credits=max_credits,
        max_courses=max_courses_hard,
        registered_codes_for_optimistic_gpa=reg_codes_used,
        probation=probation,
    )

    final_codes = [row["course_code"] for row in included]
    prereq_snapshot = _evaluate_prerequisite_snapshot(student=student, codes=final_codes, context=context)

    total_cr = sum(_decimal(row.get("credits")) for row in included)

    pl_gpa_ctx = ProjectedLevelGpaContext(
        baseline_level_gpa=opt_gpa,
        projected_level_gpa=opt_gpa,
        baseline_credits=gcredits,
        projected_credits=gcredits,
        projected_registered_codes=reg_codes_used,
        threshold=MIXING_GPA_THRESHOLD,
        threshold_attainable=opt_gpa is not None and opt_gpa >= MIXING_GPA_THRESHOLD,
        source="rules_first_semester_level",
    )

    def bucket_satisfied_by_pass_only(bk: str) -> bool:
        br = bucket_rows_for_level_v2(level_rows, bk)
        return any(row_entry_code(p) in passed_codes for p in br)

    def bucket_satisfied_by_registration_only(bk: str) -> bool:
        if bucket_satisfied_by_pass_only(bk):
            return False
        br = bucket_rows_for_level_v2(level_rows, bk)
        return any(
            row_entry_code(p) in registered_codes and row_entry_code(p) not in passed_codes for p in br
        )

    distinct_bucket_keys = _elective_distinct_bucket_keys_v2(level_rows)
    total_policy_slots, filled_capped_slots, rem_el_slots, _ = _elective_slot_plan_summary_v2(
        level_rows, passed_codes=passed_codes, registered_codes=registered_codes
    )
    raw_pass_slots = sum(1 for bk in distinct_bucket_keys if bucket_satisfied_by_pass_only(bk))
    raw_reg_slots = sum(1 for bk in distinct_bucket_keys if bucket_satisfied_by_registration_only(bk))
    consumed_pass_attr = min(raw_pass_slots, filled_capped_slots)
    consumed_reg_attr = min(raw_reg_slots, max(0, filled_capped_slots - consumed_pass_attr))

    elective_ctx = ElectiveSlotContext(
        total_slots=total_policy_slots,
        consumed_passed=consumed_pass_attr,
        consumed_registered=consumed_reg_attr,
        remaining_for_projection=rem_el_slots,
        eligible_codes={row_entry_code(pc) for pc in level_rows if elective_bucket_key_v2(pc)},
        bucket_key="rules_engine_v2",
        capacity_source="default_one_slot_bucket"
        if total_policy_slots <= 1
        else "elective_bucket_by_course_type",
    )

    current_states: list[ResolvedCurrentLevelCourseState] = []
    for pc in sorted(level_rows, key=row_sort_key_v2):
        co = resolve_course_for_row(pc)
        code = row_entry_code(pc)
        st = stage_context.stage_by_plan_course_id.get(pc.pk)
        passed = code in passed_codes
        registered = code in registered_codes and not passed
        not_done = not passed and not registered
        strict_ct_ok = normalized_official_course_type_name_strict(pc) is not None
        if not pc.active:
            npr = "Inactive curriculum row"
        elif not strict_ct_ok:
            npr = "Invalid or blank official Course Type Name on curriculum row"
        elif not co:
            npr = "No catalog course"
        else:
            npr = ""
        current_states.append(
            ResolvedCurrentLevelCourseState(
                plan_course=pc,
                course=co,
                canonical_course_code=code,
                display_code=pc.entry_code,
                title=pc.entry_title,
                course_type_name=(pc.course_type_name or "").strip(),
                requirement_type=pc.requirement_type,
                passed=passed,
                registered=registered,
                not_done=not_done,
                satisfied_by_alias_or_equivalent=False,
                projected_eligible=bool(
                    co and pc.available_for_next_projection_cycle and pc.active and strict_ct_ok
                ),
                not_projectable_reason=npr,
                stage=st,
            )
        )

    completion_summary = {
        "complete": obligations == 0,
        "remaining_obligations": obligations,
        "mode": mode,
        "rules_engine": True,
        "non_projectable_current_level": [],
    }

    sorted_level_audit = sorted(level_rows, key=row_sort_key_v2)
    unconsumed_elective_buckets = set(
        unconsumed_buckets_v2(level_rows, passed_codes=passed_codes, registered_codes=registered_codes)
    )
    elective_rep_pk: dict[str, int] = {}
    for pc in sorted_level_audit:
        bk_e = elective_bucket_key_v2(pc)
        if (
            bk_e
            and bk_e in unconsumed_elective_buckets
            and pc.active
            and pc.available_for_next_projection_cycle
            and resolve_course_for_row(pc)
            and bk_e not in elective_rep_pk
        ):
            elective_rep_pk[bk_e] = pc.pk

    rules_first_rows: list[dict[str, Any]] = []
    for pc in sorted_level_audit:
        bk = elective_bucket_key_v2(pc)
        code = row_entry_code(pc)
        display_code = pc.entry_code
        title = pc.entry_title
        req_t = pc.requirement_type
        resolution = ""
        course_state_ui = ""
        if not pc.active:
            resolution, course_state_ui = "INACTIVE_NOT_PROJECTABLE", "inactive"
        elif code in passed_codes:
            resolution, course_state_ui = "PASSED", "passed"
        elif code in registered_codes:
            resolution, course_state_ui = "REGISTERED", "registered"
        elif normalized_official_course_type_name_strict(pc) is None:
            resolution, course_state_ui = "INVALID_COURSE_TYPE_NAME", "invalid_course_type"
        elif bk:
            if bk not in unconsumed_elective_buckets:
                resolution, course_state_ui = "ELECTIVE_OPTION_NOT_NEEDED", "elective_optional"
            elif elective_rep_pk.get(bk) == pc.pk:
                resolution, course_state_ui = "ELECTIVE_BUCKET_REMAINING_OPTION", "elective_pending"
            else:
                resolution, course_state_ui = "ELECTIVE_OPTION_NOT_NEEDED", "elective_alternative"
        else:
            if not pc.available_for_next_projection_cycle:
                resolution, course_state_ui = "DEFERRED_UNAVAILABLE", "deferred_unavailable"
            elif resolve_course_for_row(pc) is None:
                resolution, course_state_ui = "DEFERRED_UNAVAILABLE", "not_linked"
            else:
                resolution, course_state_ui = "REQUIRED_REMAINING", "not_done"

        ctn = (pc.course_type_name or "").strip()
        rules_first_rows.append(
            {
                "code": display_code,
                "canonical_course_code": code,
                "title": title,
                "course_state": course_state_ui,
                "resolution": resolution,
                "course_type_name": ctn,
                "requirement_type": req_t,
                "rules_bucket": bk or ("required" if is_required_curriculum_row_v2(pc) else ""),
            }
        )

    result = _finalize_student_payload(
        student=student,
        cfg=cfg,
        context=context,
        settings=settings,
        evaluation_run=evaluation_run,
        policy_version=policy_version,
        meta_stamp="engine_v2",
        included=included,
        blocked=blocked,
        deferred=deferred,
        study_duration=study_duration,
        probation=probation_item,
        english=english,
        study_blocks=False,
        prereq_snapshot=prereq_snapshot,
        total_credits=total_cr,
        plan_only_curriculum_rows=plan_only_curriculum_rows,
        optimistic_registered_credit_sources=_optimistic_registered_credit_sources(context),
        stage_context=stage_context,
        elective_slots=elective_ctx,
        projected_level_gpa=pl_gpa_ctx,
        current_level_completion_summary=completion_summary,
        no_projection_reason="",
        repeat_to_improve_analytical_candidates=[],
        effective_max_course_context={
            "effective_max_courses": max_courses_hard if max_courses_hard < 90 else cfg.max_recommended_courses_per_student,
            "configured_max_courses": cfg.max_recommended_courses_per_student,
            "mixing_cap_applies": mode == MODE_MIXING,
            "mixing_cap": max_courses_hard if mode == MODE_MIXING else None,
            "level_cgpa_used": str(opt_gpa) if opt_gpa is not None else None,
            "max_credits": str(max_credits),
            "rules_engine_mode": mode,
            "source": "projection_engine_v2",
        },
        current_level_course_states=current_states,
    )
    if curriculum_integrity_messages:
        result["warning_flags"] = list(result.get("warning_flags") or []) + curriculum_integrity_messages
    cs = result.get("candidate_summary") or {}
    cs["rules_first_level_rows"] = rules_first_rows
    cs["projection_rules_engine"] = {
        "mode": mode,
        "remaining_obligations": obligations,
        "optimistic_level_gpa": str(opt_gpa) if opt_gpa is not None else None,
        "optimistic_registered_codes_for_level_gpa": sorted(reg_codes_used),
        "mixing_cap_uses_optimistic_level_gpa": mode == MODE_MIXING,
        "max_credits_applied": str(max_credits),
        "max_courses_applied": max_courses_hard,
        "probation": probation,
        "engine": "projection_engine_v2",
    }
    mixing_allowed = mode == MODE_MIXING
    cs["projection_engine_v2"] = {
        "engine": "projection_engine_v2",
        "curriculum_plan_id": context.curriculum_plan.pk if context.curriculum_plan else None,
        "curriculum_version": context.curriculum_plan.curriculum_version if context.curriculum_plan else "",
        "target_term": cfg.target_term,
        "current_academic_level": student.academic_level or student.level or "",
        "remaining_current_level_obligations": obligations,
        "mixing_allowed": mixing_allowed,
        "mixing_reason": (
            "Fewer than four current-level obligations remain; eligible next-level courses may be included."
            if mixing_allowed
            else (
                "Four or more current-level obligations remain; projection is current-level focused."
                if mode == MODE_CURRENT_LEVEL_ONLY
                else "Current level complete or progression-only mode."
            )
        ),
        "elective_slots_required": elective_ctx.total_slots if elective_ctx else 0,
        "elective_slots_satisfied": (elective_ctx.consumed_passed + elective_ctx.consumed_registered)
        if elective_ctx
        else 0,
        "elective_slots_remaining_for_projection": elective_ctx.remaining_for_projection if elective_ctx else 0,
        "optimistic_level_cgpa": str(opt_gpa) if opt_gpa is not None else None,
        "cap_type": (
            "probation"
            if probation
            else (
                "mixing_high"
                if mode == MODE_MIXING and opt_gpa is not None and opt_gpa >= MIXING_GPA_THRESHOLD
                else ("mixing_low" if mode == MODE_MIXING else "normal")
            )
        ),
        "credit_cap": str(max_credits),
        "course_cap": max_courses_hard,
        "total_projected_credits": str(total_cr),
        "total_projected_courses": len(included),
        "curriculum_course_type_integrity_issues": curriculum_integrity_messages,
        "mixing_decision": mixing_decision,
    }
    result["candidate_summary"] = cs
    return result

