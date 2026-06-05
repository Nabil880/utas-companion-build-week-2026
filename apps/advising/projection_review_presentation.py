"""
Web/PDF presentation layer for projection runs.

Produces stable column ordering and row payloads from normalized StudentProjection data.
Does not duplicate engine logic.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Callable, Optional

from django.db.models import Prefetch
from django.urls import reverse

from apps.catalog.models import Course

from .models import (
    CurriculumPlan,
    CurriculumPlanCourse,
    ProjectionOverrideLog,
    ProjectionRun,
    StudentProjection,
    StudentProjectionExclusion,
    StudentProjectionItem,
    StudentRuleEvaluationItem,
)
from .projection_course_labels import visible_projection_course_type_label


@dataclass(frozen=True)
class MatrixColumnDef:
    key: str
    label: str
    kind: str  # "meta" | "course"


PROJECTION_CELL_YES = "✓"
PROJECTION_CELL_NO = ""


def _compact_rule_display(item) -> str:
    if not item:
        return "—"
    status = (item.status or "").strip()
    short = (item.short_reason or "").strip()
    if short and len(short) > 48:
        short = short[:45] + "…"
    if status and short:
        return f"{status}: {short}"
    return short or status or "—"


def projection_item_notes(item: StudentProjectionItem) -> str:
    notes: list[str] = []
    source = item.source_bucket or ""
    reason = item.reason_code or ""
    metadata = item.metadata_json or {}
    if item.manually_added:
        notes.append("manually added")
    if source == StudentProjectionItem.SOURCE_REPEAT_TO_IMPROVE or reason == StudentProjectionItem.REASON_REPEAT_TO_IMPROVE:
        notes.append("repeat-to-improve")
    if source == StudentProjectionItem.SOURCE_NEXT_LEVEL:
        notes.append("mixing" if metadata.get("level_mixing_used") else "next level")
    if metadata.get("same_semester_exception_used"):
        notes.append("prerequisite exception")
    for warning in item.warning_flags_json or []:
        text = str(warning or "").replace("_", " ").strip().lower()
        if "english" in text:
            notes.append("English gate warning")
        elif text:
            notes.append(text)
    if item.override_reason:
        notes.append(item.override_reason)
    if not notes and item.reason_text:
        notes.append(item.reason_text)
    seen: set[str] = set()
    compact = []
    for note in notes:
        if note and note not in seen:
            seen.add(note)
            compact.append(note)
    return ", ".join(compact[:3]) or "—"


def _load_eval_items_by_projection(projections: list[StudentProjection]) -> dict[int, dict[str, Any]]:
    """Map projection_id -> {rule_code: StudentRuleEvaluationItem}."""
    out: dict[int, dict[str, Any]] = defaultdict(dict)
    for proj in projections:
        run = proj.evaluation_run
        if not run:
            continue
        for it in run.items.all():
            out[proj.pk][it.rule_code] = it
    return out


def _plan_course_index_for_run(run: ProjectionRun) -> dict[str, CurriculumPlanCourse]:
    """Single best CurriculumPlanCourse row per course code for stable ordering."""
    best: dict[str, CurriculumPlanCourse] = {}
    projections = run.student_projections.select_related("curriculum_plan").all()
    plan_ids = {p.curriculum_plan_id for p in projections if p.curriculum_plan_id}
    if not plan_ids:
        return best
    plan_courses = (
        CurriculumPlanCourse.objects.filter(plan_id__in=plan_ids, active=True)
        .select_related("course", "plan")
        .order_by("plan_id", "display_order", "planned_course_code", "pk")
    )
    for pc in plan_courses:
        code = pc.entry_code
        if code not in best:
            best[code] = pc
        else:
            cur = best[code]
            if (pc.display_order, pc.entry_code) < (cur.display_order, cur.entry_code):
                best[code] = pc
    return best


def _course_sort_key(code: str, plan_index: dict[str, CurriculumPlanCourse]) -> tuple:
    pc = plan_index.get(code)
    if not pc:
        return ("~~~", "~~~", 999999, code)
    sem = (pc.recommended_semester or "").strip() or "~~~"
    lev = (pc.level_bucket or "").strip() or "~~~"
    return (sem, lev, pc.display_order, code)


def _run_review_projection_queryset(run: ProjectionRun):
    return run.student_projections.select_related("student", "curriculum_plan", "evaluation_run").prefetch_related(
        Prefetch(
            "evaluation_run__items",
            queryset=StudentRuleEvaluationItem.objects.order_by("order_index", "id"),
        ),
        Prefetch(
            "items",
            queryset=StudentProjectionItem.objects.select_related("course").order_by("sort_order", "course__code"),
        ),
        Prefetch(
            "exclusions",
            queryset=StudentProjectionExclusion.objects.order_by("sort_order", "course_code", "id"),
        ),
    ).order_by("student__student_name", "student__student_id")


def load_run_review_projections(run: ProjectionRun) -> list[StudentProjection]:
    """
    Shared loader for projection run review.

    - Prefetches all data needed by both matrix and student cards.
    - Materializes plan-only curriculum rows once per request scope.
    """
    from .curriculum_catalog_link import materialize_stub_rows_for_projection_run_plans

    projections = list(_run_review_projection_queryset(run))
    materialize_stub_rows_for_projection_run_plans(projections)
    return projections


def filter_projections_for_run_review(
    projections: list[StudentProjection],
    *,
    level_filter: str = "",
    status_filter: str = "",
    warnings_only: bool = False,
) -> list[StudentProjection]:
    from apps.advising.evaluation_resolvers import _normalize_level

    out: list[StudentProjection] = []
    level_filter_raw = (level_filter or "").strip()
    level_filter_norm = _normalize_level(level_filter_raw) if level_filter_raw else ""
    for proj in projections:
        st = proj.student
        if level_filter_norm:
            level_val = _normalize_level((st.academic_level or st.level or "").strip())
            if level_val != level_filter_norm:
                continue
        rec_status = (proj.recommendation_status or "").strip()
        if status_filter and rec_status != status_filter:
            continue
        has_warn = bool(proj.warning_flags_json) or rec_status == "READY_WITH_WARNINGS"
        if warnings_only and not has_warn:
            continue
        out.append(proj)
    return out


def build_projection_matrix_presentation(
    *,
    run: ProjectionRun,
    projections: list[StudentProjection] | None = None,
    level_filter: str = "",
    status_filter: str = "",
    warnings_only: bool = False,
) -> dict[str, Any]:
    """
    Normalized matrix for web and PDF.

    Returns:
      run_header: summary dict
      metadata_columns: list of MatrixColumnDef
      course_columns: list of MatrixColumnDef (course code as key)
      rows: list of row dicts with keys matching column keys; course cells use PROJECTION_CELL_YES / PROJECTION_CELL_NO
      course_codes_ordered: list of codes (same order as course_columns)
      filtered_count / total_count
    """
    projections = projections if projections is not None else load_run_review_projections(run)
    filtered_projections = filter_projections_for_run_review(
        projections, level_filter=level_filter, status_filter=status_filter, warnings_only=warnings_only
    )
    eval_map = _load_eval_items_by_projection(projections)

    plan_index = _plan_course_index_for_run(run)
    all_codes: set[str] = set()
    for proj in projections:
        for item in proj.items.all():
            if item.included and not item.manually_removed:
                all_codes.add(item.course.code)
    course_codes_ordered = sorted(all_codes, key=lambda c: _course_sort_key(c, plan_index))

    meta_defs = [
        MatrixColumnDef("student_id", "Student ID", "meta"),
        MatrixColumnDef("student_name", "Student Name", "meta"),
        MatrixColumnDef("academic_level", "Academic Level", "meta"),
        MatrixColumnDef("intake", "Intake", "meta"),
        MatrixColumnDef("cgpa", "CGPA", "meta"),
        MatrixColumnDef("level_gpa", "Level GPA", "meta"),
        MatrixColumnDef("progression", "Progression", "meta"),
        MatrixColumnDef("english", "English", "meta"),
        MatrixColumnDef("level_mixing", "Level Mixing", "meta"),
        MatrixColumnDef("probation", "Probation", "meta"),
        MatrixColumnDef("recommendation_status", "Recommendation status", "meta"),
        MatrixColumnDef("student_detail_link", "Student detail", "meta"),
    ]
    course_defs = [MatrixColumnDef(code, code, "course") for code in course_codes_ordered]

    rows_out: list[dict[str, Any]] = []
    for proj in filtered_projections:
        st = proj.student
        items = {
            it.course.code: it
            for it in proj.items.all()
            if it.included and not it.manually_removed
        }
        ev = eval_map.get(proj.pk, {})
        progression = _compact_rule_display(ev.get("progression_eligibility"))
        english = _compact_rule_display(ev.get("english_requirement"))
        mixing = _compact_rule_display(ev.get("level_mixing"))
        probation = _compact_rule_display(ev.get("probation_undertaking"))

        level_val = (st.academic_level or st.level or "").strip()
        rec_status = (proj.recommendation_status or "").strip()
        has_warn = bool(proj.warning_flags_json) or rec_status == "READY_WITH_WARNINGS"

        row = {
            "projection_id": proj.pk,
            "student_id": st.student_id,
            "student_name": st.student_name or "",
            "academic_level": level_val or "—",
            "intake": (st.intake_semester or st.dept_entry_term_label or "").strip() or "—",
            "cgpa": str(st.cumulative_gpa) if st.cumulative_gpa is not None else "—",
            "level_gpa": str(st.level_gpa) if st.level_gpa is not None else "—",
            "progression": progression,
            "english": english,
            "level_mixing": mixing,
            "probation": probation,
            "recommendation_status": rec_status or "—",
            "has_warning": has_warn,
            "student_detail_link": reverse(
                "advising_projection_student_detail",
                kwargs={"run_id": run.pk, "projection_id": proj.pk},
            ),
        }
        for code in course_codes_ordered:
            row[code] = PROJECTION_CELL_YES if code in items else PROJECTION_CELL_NO
        rows_out.append(row)

    total_predictions = sum(len([c for c in course_codes_ordered if row[c] == PROJECTION_CELL_YES]) for row in rows_out)
    warning_students = sum(1 for row in rows_out if row["has_warning"])

    policy_ver = run.policy_version.version_number if run.policy_version else None
    curriculum_bits = []
    if run.curriculum_versions_json:
        for spec, ver in (run.curriculum_versions_json or {}).items():
            if spec and ver:
                curriculum_bits.append(f"{spec}: {ver}")
    curriculum_display = "; ".join(curriculum_bits) if curriculum_bits else "—"

    specialization = ""
    header_projections = filtered_projections or projections
    if header_projections:
        st0 = header_projections[0].student
        specialization = (st0.specialization or "").strip()
        if not specialization and header_projections[0].curriculum_plan_id:
            specialization = (header_projections[0].curriculum_plan.specialization or "").strip()

    gen_summary = run.generation_summary_json or {}
    run_header = {
        "run_id": run.pk,
        "advisor_name": run.advisor.get_full_name() or run.advisor.username,
        "target_term": run.target_term,
        "specialization": specialization or "—",
        "generated_at": run.generated_at,
        "policy_version": policy_ver,
        "curriculum_versions": curriculum_display,
        "student_count": len(rows_out),
        "total_predictions": total_predictions,
        "warning_student_count": warning_students,
        "stale": run.stale,
        "engine_config": run.engine_config_json or {},
        "projection_engine_label": gen_summary.get("projection_engine_label") or "Projection Engine v2",
    }

    return {
        "run": run,
        "run_header": run_header,
        "metadata_columns": meta_defs,
        "course_columns": course_defs,
        "all_columns": meta_defs + course_defs,
        "rows": rows_out,
        "course_codes_ordered": course_codes_ordered,
        "total_count": len(projections),
        "filtered_count": len(rows_out),
        "student_cards_total": len(projections),
        "student_cards_filtered": len(filtered_projections),
    }


def _compact_breakdown(mapping: Optional[dict]) -> str:
    if not mapping:
        return ""
    return ", ".join(f"{k}:{v}" for k, v in sorted(mapping.items()))


def build_registrar_demand_rows(run: ProjectionRun) -> list[dict[str, Any]]:
    """Enriched demand rows for registrar page from accepted frozen submission snapshots."""
    from .projection_services import aggregate_accepted_projection_submissions

    base = aggregate_accepted_projection_submissions()
    codes = [r["course_code"] for r in base]
    courses = {c.code: c for c in Course.objects.filter(code__in=codes)}
    plan_index = _plan_course_index_for_run(run)

    enriched = []
    for row in base:
        code = row["course_code"]
        course = courses.get(code)
        pc = plan_index.get(code)
        status_bits = _compact_breakdown(row.get("status_breakdown"))
        source_bits = _compact_breakdown(row.get("source_breakdown"))
        flags = " · ".join(s for s in (status_bits, source_bits) if s)
        enriched.append(
            {
                **row,
                "level_stage": pc.level_bucket if pc else "—",
                "recommended_semester": pc.recommended_semester if pc else "—",
                "course_title": course.title if course else row.get("title", ""),
                "flags_compact": flags,
            }
        )

    enriched.sort(
        key=lambda r: (
            r.get("specialization") or "",
            _course_sort_key(r["course_code"], plan_index),
        )
    )
    return enriched


def _plan_rows_current_level(
    student,
    *,
    registered_codes: set[str] | None = None,
    candidate_summary: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Curriculum plan rows tagged at the student's current level — mutually exclusive buckets.

    When ``candidate_summary.rules_first_level_rows`` is present (rules-first projection),
    those rows drive elective-bucket semantics so optional electives are not all shown as missing.

    Legacy path priority for a plan course code:
      Registered (timetable) → Passed (transcript) → Not done (remaining)
    """
    candidate_summary = candidate_summary or {}
    rf = candidate_summary.get("rules_first_level_rows")
    if rf:
        not_done: list[dict[str, Any]] = []
        passed_lvl: list[dict[str, Any]] = []
        elective_optional: list[dict[str, Any]] = []
        for row in rf:
            cc = (row.get("canonical_course_code") or "").strip()
            ctn = (row.get("course_type_name") or "").strip()
            req_t = row.get("requirement_type") or ""
            base = {
                "code": row.get("code") or cc,
                "canonical_course_code": cc,
                "title": row.get("title") or "",
                "course_type_name": ctn,
                "requirement_type": req_t,
                "requirement_type_label": visible_projection_course_type_label(
                    course_type_name=ctn,
                    requirement_type=req_t,
                ),
                "resolution": row.get("resolution") or "",
                "rules_bucket": row.get("rules_bucket") or "",
            }
            cs_ui = (row.get("course_state") or "").strip()
            if cs_ui == "passed":
                passed_lvl.append({**base, "course_state": "passed"})
            elif cs_ui in {"elective_optional", "elective_alternative"}:
                elective_optional.append({**base, "course_state": cs_ui})
            elif cs_ui in {
                "not_done",
                "elective_pending",
                "inactive",
                "deferred_unavailable",
                "not_linked",
                "invalid_course_type",
            }:
                planned_only = cs_ui == "not_linked"
                reason = ""
                if cs_ui == "inactive":
                    reason = "Inactive curriculum row"
                elif cs_ui == "deferred_unavailable":
                    reason = "Unavailable for next projection cycle"
                elif cs_ui == "not_linked":
                    reason = "Not linked to catalog"
                elif cs_ui == "invalid_course_type":
                    reason = "Invalid or blank official Course Type Name on curriculum row"
                not_done.append(
                    {
                        **base,
                        "course_state": cs_ui,
                        "planned_only": planned_only,
                        "not_projectable_reason": reason,
                    }
                )
        return not_done, passed_lvl, elective_optional

    from apps.advising.evaluation_resolvers import AdvisingContextBuilder
    from apps.advising.course_equivalencies import canonicalize_advising_course_code
    from apps.advising.projection_engine import (
        _build_projection_stage_context,
        build_resolved_current_level_course_states,
    )
    from apps.advising.timetable_import import canonical_registration_course_code

    ctx = AdvisingContextBuilder().build(student=student)
    if registered_codes is not None:
        registered_codes = {
            canonicalize_advising_course_code(canonical_registration_course_code(str(c)))
            for c in registered_codes
            if str(c).strip()
        }
    else:
        registered_codes = set(ctx.currently_registered_codes or [])
    latest_attempts = {
        canonicalize_advising_course_code(code): attempt
        for code, attempt in (ctx.latest_attempt_by_course or {}).items()
    }
    passed_codes = {code for code, attempt in latest_attempts.items() if attempt.passed}
    stage_context = _build_projection_stage_context(ctx, registered_codes=registered_codes)
    states = build_resolved_current_level_course_states(
        ctx,
        stage_context=stage_context,
        registered_codes=registered_codes,
        passed_codes=passed_codes,
    )
    not_done: list[dict[str, Any]] = []
    passed_rows: list[dict[str, Any]] = []
    registered_rows: list[dict[str, Any]] = []
    for state in states:
        ctn = state.course_type_name
        row = {
            "code": state.display_code,
            "canonical_course_code": state.canonical_course_code,
            "title": state.title,
            "course_state": "not_done",
            "course_type_name": ctn,
            "requirement_type": state.requirement_type,
            "requirement_type_label": visible_projection_course_type_label(
                course_type_name=ctn,
                requirement_type=state.requirement_type,
            ),
            "projected_eligible": state.projected_eligible,
            "not_projectable_reason": state.not_projectable_reason,
            "satisfied_by_alias_or_equivalent": state.satisfied_by_alias_or_equivalent,
        }
        if state.registered:
            registered_rows.append({**row, "course_state": "registered"})
        elif state.passed:
            passed_rows.append({**row, "course_state": "passed"})
        elif state.not_done:
            not_done.append({**row, "planned_only": state.course is None})
    return not_done, passed_rows, []


def build_projection_run_student_cards(
    *,
    run: ProjectionRun,
    projections: list[StudentProjection] | None = None,
    level_filter: str = "",
    status_filter: str = "",
    warnings_only: bool = False,
    invalid_add_forms: dict[int, Any] | None = None,
    open_target_student_id: str = "",
    force_include_student_id: str = "",
) -> list[dict[str, Any]]:
    """
    Student-level collapsible cards for run review: summary fields + four course sections.

    Uses the same level/status/warnings filters as the matrix. ``invalid_add_forms`` maps
    ``projection.pk`` → bound ``ProjectionManualCoursePickForm`` for inline re-render after errors.
    """
    from apps.advising.course_equivalencies import canonicalize_advising_course_code
    from apps.advising.forms import ProjectionManualCoursePickForm
    from apps.advising.projection_engine import canonical_projection_course_code
    from apps.advising.projection_services import merged_current_registration_rows_for_profile
    from apps.advising.timetable_import import canonical_registration_course_code
    from apps.advising.workspace_services import _decorate_student

    from .dashboard_services import attach_evaluation_run_for_dashboard, decorate_student_dashboard

    invalid_add_forms = invalid_add_forms or {}
    base = projections if projections is not None else load_run_review_projections(run)
    # ensure override logs are available for cards without re-querying projections/plan materialization
    proj_ids = [p.pk for p in base]
    override_by_proj: dict[int, list[ProjectionOverrideLog]] = defaultdict(list)
    for log in (
        ProjectionOverrideLog.objects.filter(projection_id__in=proj_ids)
        .select_related("course", "actor")
        .order_by("-created_at")
    ):
        override_by_proj[log.projection_id].append(log)

    projections = base
    filtered = filter_projections_for_run_review(
        projections, level_filter=level_filter, status_filter=status_filter, warnings_only=warnings_only
    )
    if force_include_student_id:
        sid = (force_include_student_id or "").strip()
        if sid and all((p.student.student_id or "").strip() != sid for p in filtered):
            for p in projections:
                if (p.student.student_id or "").strip() == sid:
                    filtered = [p, *filtered]
                    break

    cards: list[dict[str, Any]] = []
    for projection in filtered:
        if projection.curriculum_plan_id:
            projection.curriculum_plan = CurriculumPlan.objects.prefetch_related(
                Prefetch(
                    "plan_courses",
                    queryset=CurriculumPlanCourse.objects.filter(active=True).select_related("course").order_by(
                        "display_order", "planned_course_code", "pk"
                    ),
                )
            ).get(pk=projection.curriculum_plan_id)

        student = projection.student
        _decorate_student(student)
        attach_evaluation_run_for_dashboard(student, projection.evaluation_run)
        decorate_student_dashboard(student)

        plan_course_by_code: dict[str, CurriculumPlanCourse] = {}
        if getattr(projection, "curriculum_plan", None):
            for pc in projection.curriculum_plan.plan_courses.all():
                plan_course_by_code.setdefault(canonicalize_advising_course_code(pc.entry_code), pc)

        registered = merged_current_registration_rows_for_profile(student)
        for row in registered:
            row["course_state"] = "registered"
            cc_reg = canonicalize_advising_course_code(canonical_registration_course_code(row.get("course_code") or ""))
            pc_match = plan_course_by_code.get(cc_reg)
            ctn_reg = (pc_match.course_type_name or "").strip() if pc_match else ""
            row["course_type_name"] = ctn_reg
            row["course_type_label"] = visible_projection_course_type_label(
                course_type_name=ctn_reg,
                requirement_type=pc_match.requirement_type if pc_match else "",
            )

        registered_set = {
            canonicalize_advising_course_code(canonical_registration_course_code(r.get("course_code") or ""))
            for r in registered
        }

        cs_summary = projection.candidate_summary_json or {}
        pe_v2_summary = cs_summary.get("projection_engine_v2") or {}
        mixing_decision = pe_v2_summary.get("mixing_decision") or {}
        not_done, passed_lvl, elective_optional_rows = _plan_rows_current_level(
            student,
            registered_codes=registered_set,
            candidate_summary=cs_summary,
        )
        items = list(projection.items.all())
        active_next = [item for item in items if item.included and not item.manually_removed]
        active_next.sort(key=lambda x: (x.sort_order, x.course.code))
        for item in active_next:
            item.course_state = "next_semester"
            item.review_notes = projection_item_notes(item)
        projected_total_credits = sum((item.credits or item.course.credit_hours or 0) for item in active_next)
        removed_generated = [item for item in items if item.manually_removed and not item.manually_added]

        blocked_deferred_rows: list[StudentProjectionExclusion] = []
        for ex in projection.exclusions.all():
            if ex.reason_code == StudentProjectionExclusion.REASON_BLOCKED_ENGLISH_GATE:
                ex.presentation_reason_title = "English advisory (legacy)"
                base = (ex.reason_text or "").strip()
                suffix = "Older runs stored this code as a block; English is advisory-only for current projections."
                ex.presentation_reason_detail = f"{base} — {suffix}" if base else suffix
            else:
                ex.presentation_reason_title = None
                ex.presentation_reason_detail = None
            blocked_deferred_rows.append(ex)

        passed_set = {canonicalize_advising_course_code(r.get("canonical_course_code") or r["code"]) for r in passed_lvl}
        not_done_set = {canonicalize_advising_course_code(r.get("canonical_course_code") or r["code"]) for r in not_done}

        for item in active_next:
            tags: list[str] = []
            if item.manually_added:
                cc = canonicalize_advising_course_code(canonical_registration_course_code(item.course.code))
                if cc in passed_set:
                    tags.append("Also on passed (level)")
                if cc in not_done_set:
                    tags.append("Also on not done (level)")
                if cc in registered_set:
                    tags.append("Also registered (timetable)")
            item.run_review_badges = tags

        engine_preds = (projection.engine_payload_json or {}).get("predicted_courses") or []
        engine_codes = [(row.get("course_code") or "").strip() for row in engine_preds if row.get("course_code")]

        audit_logs = (override_by_proj.get(projection.pk) or [])[:40]

        prefix = f"p{projection.pk}"
        if projection.pk in invalid_add_forms:
            add_form = invalid_add_forms[projection.pk]
        else:
            add_form = ProjectionManualCoursePickForm(
                prefix=prefix,
                projection=projection,
                student=student,
                curriculum_plan=projection.curriculum_plan,
            )

        keep_open = bool(open_target_student_id and (student.student_id or "").strip() == open_target_student_id) or (
            projection.pk in invalid_add_forms
        )

        cards.append(
            {
                "projection": projection,
                "student": student,
                "not_done_rows": not_done,
                "elective_optional_rows": elective_optional_rows,
                "passed_level_rows": passed_lvl,
                "registered_rows": registered,
                "next_semester_items": active_next,
                "projected_total_credits": projected_total_credits,
                "removed_generated_items": removed_generated,
                "blocked_deferred_rows": blocked_deferred_rows,
                "engine_predicted_codes": engine_codes,
                "override_logs": audit_logs,
                "add_course_form": add_form,
                "form_prefix": prefix,
                "keep_open": keep_open,
                "mixing_decision": mixing_decision,
            }
        )
    return cards
