"""
Read-only deployment preflight checks for active curriculum plans and Projection Engine v2.

The database ``CurriculumPlanCourse`` rows are the registrar-approved source of truth — not Python
canonical modules. Canonical data is only used for optional diagnostics when requested.
"""

from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.utils import timezone

from apps.advising.curriculum_course_type_integrity import (
    OFFICIAL_COURSE_TYPE_NAMES,
    is_official_course_type_name,
)
from apps.advising.data.prerequisite_storage import normalize_prerequisite_corequisite_storage
from apps.advising.evaluation_engine import RuleEvaluationEngine
from apps.advising.course_equivalencies import (
    canonicalize_advising_course_code,
    course_equivalency_note,
    is_legacy_equivalent_code,
    is_unmapped_watchlist_legacy,
    legacy_mapping_pairs_for_display,
)
from apps.advising.evaluation_resolvers import (
    AdvisingContextBuilder,
    _extract_course_attempts_from_text,
    _clean as _adv_line_clean,
    _next_level,
    _normalize_level,
)
from apps.advising.models import AdvisingStudentProfile, CurriculumPlan, CurriculumPlanCourse as CPC, ProjectionRun
from apps.advising.projection_engine import (
    _projection_simulation_items,
    canonical_projection_course_code,
    config_from_settings,
    history_passed_course_codes_from_attempts,
)
from apps.advising.projection_engine_v2 import (
    generate_projection_engine_v2,
)
from apps.advising.projection_rules_engine import (
    MIXING_GPA_THRESHOLD,
    MIXING_HIGH_GPA_MAX_CREDITS,
    MIXING_LOW_GPA_MAX_CREDITS,
    MODE_CURRENT_LEVEL_ONLY,
    MODE_MIXING,
    TARGET_CREDITS_NORMAL,
    PROBATION_MAX_CREDITS,
    plan_level_key,
)
from apps.advising.projection_course_labels import (
    normalized_official_course_type_name_strict,
    plan_course_row_is_elective_for_projection,
)
from apps.advising.projection_engine_v2 import is_required_curriculum_row_v2
from apps.advising.projection_services import get_projection_settings
from apps.advising.timetable_import import canonical_registration_course_code

# Codes commonly checked when validating transcript parsing vs uploaded PDF (diagnostic only).
TRANSCRIPT_SPOTCHECK_CODES = (
    "ENTW1200",
    "PHYS1211",
    "MATH1200",
    "EERE2201",
    "EGCO3130",
    "EGCO3240",
)
# Foundation / non-plan codes that may appear in prerequisite strings (read-only check).
DEFAULT_ALLOWED_EXTERNAL_PREREQ_CODES = frozenset(
    {
        "FPMP0003",
        "NONE",
    }
)

LEGACY_CTN_TOKENS = frozenset({"Support", "Specialization", "Foundation"})


@dataclass
class PreflightIssue:
    check_type: str
    severity: str  # "fail" | "warning" | "info"
    message: str
    specialization: str = ""
    curriculum_version: str = ""
    student_id: str = ""
    level: str = ""
    course_code: str = ""


@dataclass
class PreflightResult:
    issues: list[PreflightIssue] = field(default_factory=list)
    plan_stats: list[dict[str, Any]] = field(default_factory=list)
    student_stats: list[dict[str, Any]] = field(default_factory=list)

    def add(
        self,
        *,
        check_type: str,
        severity: str,
        message: str,
        specialization: str = "",
        curriculum_version: str = "",
        student_id: str = "",
        level: str = "",
        course_code: str = "",
    ) -> None:
        self.issues.append(
            PreflightIssue(
                check_type=check_type,
                severity=severity,
                message=message,
                specialization=specialization,
                curriculum_version=curriculum_version,
                student_id=student_id,
                level=level,
                course_code=course_code,
            )
        )


def _entry_code_upper(pc: CPC) -> str:
    if pc.course_id:
        return (pc.course.code or "").strip().upper()
    return (pc.planned_course_code or "").strip().upper()


def _row_title(pc: CPC) -> str:
    return (pc.workbook_course_title or "").strip() or (pc.planned_course_title or "").strip() or (
        pc.course.title if pc.course_id else ""
    )


def audit_active_plan_integrity(
    plan: CurriculumPlan,
    *,
    result: PreflightResult,
) -> None:
    """Section 1: DB plan is truth — validate every CurriculumPlanCourse row."""
    rows = list(plan.plan_courses.select_related("course").all())
    spec = plan.specialization
    ver = plan.curriculum_version
    stats: dict[str, Any] = {
        "specialization": spec,
        "curriculum_version": ver,
        "plan_id": plan.pk,
        "total_rows": len(rows),
        "distinct_course_type_names": sorted({(r.course_type_name or "").strip() for r in rows if (r.course_type_name or "").strip()}),
        "rows_by_level_semester": Counter(),
        "invalid_row_codes": [],
    }

    seen_codes: dict[str, list[int]] = defaultdict(list)
    order_groups: dict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)

    for pc in rows:
        if not pc.active:
            continue
        code = _entry_code_upper(pc)
        sem = (pc.semester_in_level or "").strip() or "?"
        lb = (pc.level_bucket or "").strip() or "?"
        stats["rows_by_level_semester"][f"{lb} / {sem}"] += 1
        if code:
            seen_codes[code].append(pc.pk)
        order_groups[(lb, sem)].append((pc.display_order, pc.pk))

        raw_ct = " ".join(str(pc.course_type_name or "").strip().split())
        if not raw_ct:
            result.add(
                check_type="plan_course_type_blank",
                severity="fail",
                message=f"Blank course_type_name for plan row pk={pc.pk} code={code or '(missing)'}",
                specialization=spec,
                curriculum_version=ver,
                course_code=code,
            )
        elif raw_ct in LEGACY_CTN_TOKENS:
            result.add(
                check_type="plan_legacy_course_type_name",
                severity="fail",
                message=f"Legacy Course Type Name {raw_ct!r} for {code}",
                specialization=spec,
                curriculum_version=ver,
                course_code=code,
            )
        elif not is_official_course_type_name(raw_ct):
            result.add(
                check_type="plan_invalid_course_type_name",
                severity="fail",
                message=f"Non-official course_type_name {raw_ct!r} for {code}",
                specialization=spec,
                curriculum_version=ver,
                course_code=code,
            )

        if not code:
            result.add(
                check_type="plan_missing_course_code",
                severity="fail",
                message=f"Missing course code (no catalog link and no planned_course_code) pk={pc.pk}",
                specialization=spec,
                curriculum_version=ver,
            )

        title = _row_title(pc)
        if not title:
            result.add(
                check_type="plan_missing_title",
                severity="fail",
                message=f"Missing course title for {code or pc.pk}",
                specialization=spec,
                curriculum_version=ver,
                course_code=code,
            )

        if pc.credit_hours is None:
            result.add(
                check_type="plan_missing_credit_hours",
                severity="fail",
                message=f"Missing credit_hours for {code}",
                specialization=spec,
                curriculum_version=ver,
                course_code=code,
            )

        if not (pc.level_bucket or "").strip():
            result.add(
                check_type="plan_missing_level_bucket",
                severity="fail",
                message=f"Missing level_bucket for {code}",
                specialization=spec,
                curriculum_version=ver,
                course_code=code,
            )

        if not (pc.semester_in_level or "").strip():
            result.add(
                check_type="plan_missing_semester_in_level",
                severity="fail",
                message=f"Missing semester_in_level for {code}",
                specialization=spec,
                curriculum_version=ver,
                course_code=code,
            )

    for code, pks in seen_codes.items():
        if len(pks) > 1:
            result.add(
                check_type="plan_duplicate_course_code",
                severity="fail",
                message=f"Duplicate normalized course code {code} in plan (pks={pks})",
                specialization=spec,
                curriculum_version=ver,
                course_code=code,
            )

    for (lb, sem), pairs in order_groups.items():
        orders = [p[0] for p in pairs]
        if len(orders) > 1 and orders != sorted(orders):
            result.add(
                check_type="plan_display_order",
                severity="warning",
                message=f"display_order not monotonic for level={lb!r} semester={sem!r}",
                specialization=spec,
                curriculum_version=ver,
            )

    stats["rows_by_level_semester"] = dict(stats["rows_by_level_semester"])
    result.plan_stats.append(stats)


def _split_prereq_tokens(raw: str) -> list[str]:
    s = normalize_prerequisite_corequisite_storage(raw)
    if not s:
        return []
    return [p.strip().upper() for p in s.split(" and ") if p.strip()]


def audit_prerequisites_for_plan(
    plan: CurriculumPlan,
    *,
    allowed_external_prereq: frozenset[str],
    result: PreflightResult,
) -> None:
    """Section 2: prerequisite/corequisite codes exist on plan or external allowlist."""
    plan_codes = {_entry_code_upper(pc) for pc in plan.plan_courses.all() if _entry_code_upper(pc)}
    allow = plan_codes | allowed_external_prereq | {""}

    for pc in plan.plan_courses.select_related("course").all():
        if not pc.active:
            continue
        code = _entry_code_upper(pc)
        for field_name, raw in (("prerequisite", pc.prerequisite_code), ("corequisite", pc.corequisite_code)):
            for tok in _split_prereq_tokens(raw or ""):
                if tok in allow:
                    continue
                result.add(
                    check_type=f"plan_{field_name}_unknown_code",
                    severity="warning",
                    message=f"{field_name} references {tok} not found on plan for row {code}",
                    specialization=plan.specialization,
                    curriculum_version=plan.curriculum_version,
                    course_code=code,
                )


def audit_elective_structure(plan: CurriculumPlan, result: PreflightResult) -> None:
    """Section 3: elective buckets — counts and required-vs-elective sanity."""
    rows = [pc for pc in plan.plan_courses.all() if pc.active]
    spec = plan.specialization
    ver = plan.curriculum_version
    by_bucket: dict[str, int] = defaultdict(int)
    for pc in rows:
        lk = plan_level_key(pc)
        ct = normalized_official_course_type_name_strict(pc)
        if ct and ct in OFFICIAL_COURSE_TYPE_NAMES:
            by_bucket[f"{lk}:{ct}"] += 1
        if is_required_curriculum_row_v2(pc) and plan_course_row_is_elective_for_projection(pc):
            result.add(
                check_type="elective_required_overlap",
                severity="warning",
                message=f"Row {_entry_code_upper(pc)} is both required and elective per v2 helpers (check course_type_name)",
                specialization=spec,
                curriculum_version=ver,
                course_code=_entry_code_upper(pc),
            )

    result.plan_stats.append(
        {
            "specialization": spec,
            "curriculum_version": ver,
            "elective_bucket_counts": dict(by_bucket),
        }
    )


class _EvalItemsProxy:
    def __init__(self, items: list[Any]):
        self._items = items

    def all(self) -> list[Any]:
        return self._items


class PreflightEvaluationRunShim:
    """Mimics StudentRuleEvaluationRun for projection finalize (read-only / no DB row)."""

    pk: int | None = None
    policy_version_id: int | None = None
    snapshot_fingerprint: str = ""

    def __init__(self, items: list[Any]):
        self.items = _EvalItemsProxy(items)
        self.evaluated_at = timezone.now()


def run_projection_engine_v2_dry(
    *,
    student: AdvisingStudentProfile,
    target_term: str,
) -> dict[str, Any]:
    settings = get_projection_settings()
    cfg = config_from_settings(settings, target_term=target_term)
    engine = RuleEvaluationEngine()
    context, evaluation = engine.evaluate(student=student)
    items_snapshot = list(evaluation.results)
    shim_run = PreflightEvaluationRunShim(items_snapshot)
    proj_snap = _projection_simulation_items(student, context) or items_snapshot
    return generate_projection_engine_v2(
        student=student,
        settings=settings,
        cfg=cfg,
        context=context,
        evaluation_run=shim_run,
        items_snapshot=items_snapshot,
        projection_items_snapshot=proj_snap,
    )


def _strip_norm_code(value: str) -> str:
    return (value or "").strip().upper().replace(" ", "")


def _loose_grade_row_course_codes(transcript_text: str) -> set[str]:
    """
    Heuristic: lines that start with a course code and end like a grade row (P/F/W).
    Used only to detect transcript rows the strict parser may have missed.
    """
    out: set[str] = set()
    for raw_line in (transcript_text or "").splitlines():
        line = _adv_line_clean(raw_line)
        if not line:
            continue
        if not re.search(r"(?:\bP\s*|\bF\s*|\bW\s*)$", line):
            continue
        m = re.match(r"^([A-Z]{3,}\d{3,})\s+", line)
        if m:
            out.add(canonicalize_advising_course_code(m.group(1)))
    return out


def audit_student_input_confidence(
    student: AdvisingStudentProfile,
    plan: CurriculumPlan | None,
    result: PreflightResult,
) -> dict[str, Any]:
    """Section 4: transcript/registrations vs plan (read-only)."""
    ctx = AdvisingContextBuilder().build(student=student)
    attempts = list(ctx.course_attempts or [])
    reg_codes = set(ctx.currently_registered_codes or [])
    plan_codes = {_entry_code_upper(pc) for pc in (plan.plan_courses.all() if plan else []) if _entry_code_upper(pc)}

    projection_alias_notes: list[str] = []
    for a in attempts:
        if not a.course_code:
            continue
        raw_n = _strip_norm_code(a.course_code)
        proj_can = canonical_projection_course_code(a.course_code)
        adv_can = canonicalize_advising_course_code(a.course_code)
        if raw_n and proj_can and raw_n != proj_can:
            projection_alias_notes.append(f"{a.course_code}->{proj_can}")
        # Legacy map applied on top of projection alias
        if proj_can and adv_can and proj_can != adv_can and is_legacy_equivalent_code(a.course_code):
            pass  # captured in mapped_legacy_pairs

    history_passed = history_passed_course_codes_from_attempts(attempts)

    canonical_per_raw = [canonicalize_advising_course_code(a.course_code) for a in attempts if a.course_code]
    unique_canonical = sorted({c for c in canonical_per_raw if c})

    mapped_legacy_pairs: list[str] = []
    seen_ml: set[str] = set()
    for a in attempts:
        if a.course_code and is_legacy_equivalent_code(a.course_code):
            key = f"{_strip_norm_code(a.course_code)}->{canonicalize_advising_course_code(a.course_code)}"
            if key not in seen_ml:
                seen_ml.add(key)
                mapped_legacy_pairs.append(key)

    unknown_attempt_canonical = [c for c in unique_canonical if plan_codes and c not in plan_codes]
    unknown_reg = [c for c in sorted(reg_codes) if plan_codes and c not in plan_codes]

    spotcheck: dict[str, Any] = {}
    for label in TRANSCRIPT_SPOTCHECK_CODES:
        identity = canonicalize_advising_course_code(label)
        rows_for_identity = [
            a for a in attempts if canonicalize_advising_course_code(a.course_code) == identity
        ]
        spotcheck[label] = {
            "advising_identity_code": identity,
            "equivalency_note": course_equivalency_note(label) if is_legacy_equivalent_code(label) else "",
            "attempt_rows_for_identity": len(rows_for_identity),
            "any_passed_attempt": any(a.passed for a in rows_for_identity),
            "in_full_history_passed_set": identity in history_passed,
        }

    artifact_text = ""
    if student.latest_transcript_artifact_id and student.latest_transcript_artifact and student.latest_transcript_artifact.file:
        trf = student.latest_transcript_artifact.file
        trf.open("rb")
        try:
            from apps.advising.services import _extract_pdf_text

            artifact_text = _extract_pdf_text(trf.read())
        finally:
            trf.close()

    parsed_canonical_set = {c for c in canonical_per_raw if c}
    loose_grade_codes = _loose_grade_row_course_codes(artifact_text)
    parse_gap_codes = sorted(loose_grade_codes - parsed_canonical_set)
    direct_reparse_count = len(_extract_course_attempts_from_text(artifact_text)) if artifact_text else 0
    parser_count_mismatch = bool(artifact_text) and direct_reparse_count != len(attempts)

    sf = student.source_freshness_json or {}
    art = student.latest_transcript_artifact
    profile_updated_iso = student.updated_at.isoformat() if student.updated_at else ""
    artifact_created_iso = art.created_at.isoformat() if art and art.created_at else ""
    profile_older_than_artifact = bool(
        student.updated_at and art and art.created_at and student.updated_at < art.created_at
    )

    st = {
        "student_id": student.student_id,
        "profile_pk": student.pk,
        "profile_created_at": student.created_at.isoformat() if student.created_at else "",
        "profile_updated_at": profile_updated_iso,
        "transcript_artifact_id": art.pk if art else None,
        "transcript_artifact_original_name": (art.original_name if art else "") or "",
        "transcript_artifact_created_at": artifact_created_iso,
        "transcript_imported_at": sf.get("transcript_imported_at") or "",
        "transcript_refreshed_at": sf.get("transcript_refreshed_at") or "",
        "source_freshness_advisee_report_refreshed_at": sf.get("advisee_report_refreshed_at") or "",
        "profile_updated_before_artifact_created": profile_older_than_artifact,
        "artifact_pdf_text_chars": len(artifact_text),
        "transcript_parser_direct_reparse_attempt_count": direct_reparse_count,
        "transcript_parser_context_builder_attempt_count": len(attempts),
        "transcript_parser_count_mismatch": parser_count_mismatch,
        "transcript_loose_grade_row_codes_count": len(loose_grade_codes),
        "transcript_parse_gap_codes_vs_loose_heuristic": parse_gap_codes,
        "attempt_count": len(attempts),
        "registration_count": len(reg_codes),
        "raw_transcript_codes_sample": sorted({_strip_norm_code(a.course_code) for a in attempts if a.course_code})[
            :40
        ],
        "canonical_transcript_codes_after_mapping_sample": unique_canonical[:40],
        "passed_canonical_codes_sorted": sorted(history_passed),
        "mapped_legacy_equivalents": mapped_legacy_pairs,
        "unknown_transcript_codes_canonical_sample": sorted(set(unknown_attempt_canonical))[:25],
        "unknown_registration_codes_sample": unknown_reg[:25],
        "projection_alias_notes_sample": projection_alias_notes[:20],
        "approved_legacy_equivalency_map_pairs": legacy_mapping_pairs_for_display(),
        "has_transcript_artifact": bool(student.latest_transcript_artifact_id),
        "transcript_passed_distinct_codes_count": len(history_passed),
        "UNEN1203_passed_in_full_transcript_history": "UNEN1203" in history_passed,
        "transcript_spotcheck": spotcheck,
        "unmapped_legacy_watchlist_hits": sorted(
            {c for c in unknown_attempt_canonical if is_unmapped_watchlist_legacy(c)}
        ),
    }

    if parser_count_mismatch:
        result.add(
            check_type="transcript_parser_count_mismatch",
            severity="fail",
            message=(
                f"Transcript course row count from AdvisingContextBuilder ({len(attempts)}) does not match "
                f"a direct re-parse of the same artifact file ({direct_reparse_count})."
            ),
            student_id=student.student_id,
        )
    if parse_gap_codes:
        result.add(
            check_type="transcript_profile_stale_or_parse_incomplete",
            severity="fail",
            message=(
                "PROFILE_STALE_OR_INCOMPLETE: grade-like lines suggest these course codes were not parsed: "
                + ", ".join(parse_gap_codes[:20])
            ),
            student_id=student.student_id,
        )

    if not plan:
        result.add(
            check_type="student_no_active_plan",
            severity="fail",
            message=f"No active curriculum plan for specialization {student.specialization!r}",
            student_id=student.student_id,
        )
    if not student.latest_transcript_artifact_id:
        result.add(
            check_type="student_missing_transcript",
            severity="warning",
            message="No transcript artifact; projection invariants may be skipped",
            student_id=student.student_id,
        )
    for c in unknown_attempt_canonical[:10]:
        if is_unmapped_watchlist_legacy(c):
            result.add(
                check_type="transcript_unmapped_legacy_no_equivalent",
                severity="warning",
                message=(
                    f"Transcript code {c} has no approved current-plan equivalent in the legacy map "
                    f"(see course_equivalencies.UNMAPPED_LEGACY_WATCHLIST)."
                ),
                student_id=student.student_id,
                course_code=c,
            )
        else:
            result.add(
                check_type="transcript_code_not_on_plan",
                severity="warning",
                message=f"Transcript identity {c} not found on active plan (after equivalency mapping)",
                student_id=student.student_id,
                course_code=c,
            )
    for pair in mapped_legacy_pairs[:5]:
        result.add(
            check_type="transcript_mapped_legacy_equivalent",
            severity="info",
            message=f"Mapped legacy transcript code: {pair.replace('->', ' -> ')}",
            student_id=student.student_id,
        )
    for c in unknown_reg[:10]:
        result.add(
            check_type="registration_code_not_on_plan",
            severity="warning",
            message=f"Registration {c} not found on active plan",
            student_id=student.student_id,
            course_code=c,
        )

    result.student_stats.append(st)
    return st


def _decimal_sum_predicted(predicted: list[dict[str, Any]]) -> Decimal:
    total = Decimal("0")
    for row in predicted or []:
        total += Decimal(str(row.get("credits") or "0"))
    return total


def audit_projection_invariants(
    *,
    student: AdvisingStudentProfile,
    plan: CurriculumPlan,
    data: dict[str, Any],
    result: PreflightResult,
) -> None:
    """Section 5: dry-run v2 output invariants."""
    spec = plan.specialization
    ver = plan.curriculum_version
    sid = student.student_id
    level = student.academic_level or student.level or ""

    pred = [p for p in (data.get("predicted_courses") or []) if isinstance(p, dict)]
    pred_codes = {canonicalize_advising_course_code(p.get("course_code") or "") for p in pred if p.get("course_code")}
    blocked = data.get("blocked_courses") or []
    deferred = data.get("deferred_courses") or []

    ctx = AdvisingContextBuilder().build(student=student)
    passed = {
        canonicalize_advising_course_code(k)
        for k, v in (ctx.latest_attempt_by_course or {}).items()
        if v and getattr(v, "passed", False)
    }
    registered = set(ctx.currently_registered_codes or [])

    plan_by_code = {_entry_code_upper(pc): pc for pc in plan.plan_courses.select_related("course").all()}

    for p in pred:
        c = canonicalize_advising_course_code(p.get("course_code") or "")
        ctn = " ".join(str(p.get("course_type_name") or "").split())
        if ctn in LEGACY_CTN_TOKENS or (ctn and not is_official_course_type_name(ctn)):
            result.add(
                check_type="projection_invalid_course_type_in_row",
                severity="fail",
                message=f"Predicted row has invalid course_type_name {ctn!r} for {c}",
                specialization=spec,
                curriculum_version=ver,
                student_id=sid,
                level=level,
                course_code=c,
            )
        if not ctn.strip():
            result.add(
                check_type="projection_blank_course_type_in_row",
                severity="fail",
                message=f"Predicted row blank course_type_name for {c}",
                specialization=spec,
                curriculum_version=ver,
                student_id=sid,
                course_code=c,
            )
        if c in passed:
            result.add(
                check_type="projection_duplicate_passed",
                severity="fail",
                message=f"Projected course {c} already passed",
                specialization=spec,
                curriculum_version=ver,
                student_id=sid,
                course_code=c,
            )
        if c in registered:
            result.add(
                check_type="projection_duplicate_registered",
                severity="fail",
                message=f"Projected course {c} already registered",
                specialization=spec,
                curriculum_version=ver,
                student_id=sid,
                course_code=c,
            )
        if c and c not in plan_by_code:
            result.add(
                check_type="projection_not_in_plan",
                severity="fail",
                message=f"Projected course {c} not found in active plan",
                specialization=spec,
                curriculum_version=ver,
                student_id=sid,
                course_code=c,
            )
        cred = p.get("credits")
        try:
            if cred is not None and Decimal(str(cred)) <= 0:
                raise ValueError
        except Exception:
            result.add(
                check_type="projection_missing_credits",
                severity="fail",
                message=f"Missing or invalid credits for projected {c}",
                specialization=spec,
                curriculum_version=ver,
                student_id=sid,
                course_code=c,
            )

    summary = data.get("candidate_summary") or {}
    rules_rows = summary.get("rules_first_level_rows") or []
    pre = summary.get("projection_rules_engine") or {}
    mode_pre = pre.get("mode") or ""
    opt_gpa = pre.get("optimistic_level_gpa")
    try:
        opt_dec = Decimal(str(opt_gpa)) if opt_gpa not in (None, "") else None
    except Exception:
        opt_dec = None
    max_cred_applied = pre.get("max_credits_applied")
    try:
        max_cr = Decimal(str(max_cred_applied)) if max_cred_applied not in (None, "") else None
    except Exception:
        max_cr = None

    total_cr = _decimal_sum_predicted(pred)
    prob = bool(getattr(student, "is_on_probation", False))

    if prob and total_cr > PROBATION_MAX_CREDITS:
        result.add(
            check_type="projection_probation_cap",
            severity="fail",
            message=f"Probation: projected credits {total_cr} exceed {PROBATION_MAX_CREDITS}",
            specialization=spec,
            curriculum_version=ver,
            student_id=sid,
        )

    if mode_pre == MODE_MIXING and opt_dec is not None and max_cr is not None:
        if opt_dec < MIXING_GPA_THRESHOLD and total_cr > MIXING_LOW_GPA_MAX_CREDITS:
            result.add(
                check_type="projection_mixing_low_cap",
                severity="fail",
                message=f"Mixing low-GPA band: credits {total_cr} > {MIXING_LOW_GPA_MAX_CREDITS}",
                specialization=spec,
                curriculum_version=ver,
                student_id=sid,
            )
        if opt_dec >= MIXING_GPA_THRESHOLD and total_cr > MIXING_HIGH_GPA_MAX_CREDITS:
            result.add(
                check_type="projection_mixing_high_cap",
                severity="fail",
                message=f"Mixing high-GPA band: credits {total_cr} > {MIXING_HIGH_GPA_MAX_CREDITS}",
                specialization=spec,
                curriculum_version=ver,
                student_id=sid,
            )

    if mode_pre != MODE_MIXING and not prob and total_cr > TARGET_CREDITS_NORMAL + Decimal("0.01"):
        # Normal progression target — warn only if far over (policy may allow)
        if total_cr > TARGET_CREDITS_NORMAL + Decimal("3"):
            result.add(
                check_type="projection_normal_credit_target",
                severity="warning",
                message=f"Non-mixing projection total credits {total_cr} above typical {TARGET_CREDITS_NORMAL}",
                specialization=spec,
                curriculum_version=ver,
                student_id=sid,
            )

    cur_level_key = _normalize_level(student.academic_level or student.level or "")
    next_level_key = _next_level(cur_level_key)
    next_row_codes = {
        _entry_code_upper(pc)
        for pc in plan.plan_courses.all()
        if pc.active and next_level_key and _normalize_level(pc.level_bucket or "") == next_level_key
    }
    for p in pred:
        c = canonicalize_advising_course_code(p.get("course_code") or "")
        if mode_pre == MODE_CURRENT_LEVEL_ONLY and c and c in next_row_codes:
            result.add(
                check_type="projection_next_level_while_current_only_mode",
                severity="fail",
                message=f"Mode is current-level-only but next-level course {c} is projected",
                specialization=spec,
                curriculum_version=ver,
                student_id=sid,
                course_code=c,
            )

    # Required row consistency: not_done required must be predicted/blocked/deferred
    blocked_codes = {canonicalize_advising_course_code(b.get("course_code") or "") for b in blocked if b.get("course_code")}
    deferred_codes = {canonicalize_advising_course_code(b.get("course_code") or "") for b in deferred if b.get("course_code")}

    for row in rules_rows:
        if row.get("course_state") != "not_done":
            continue
        ccode = canonicalize_advising_course_code(row.get("canonical_course_code") or row.get("code") or "")
        if not ccode:
            continue
        pc = plan_by_code.get(ccode)
        if not pc or not is_required_curriculum_row_v2(pc):
            continue
        if ccode in passed or ccode in registered:
            continue
        if row.get("resolution") == "INVALID_COURSE_TYPE_NAME":
            continue
        ok = ccode in pred_codes or ccode in blocked_codes or ccode in deferred_codes
        if not ok:
            result.add(
                check_type="projection_required_row_orphan",
                severity="fail",
                message=f"Required current-level course {ccode} not_done but not projected/blocked/deferred",
                specialization=spec,
                curriculum_version=ver,
                student_id=sid,
                course_code=ccode,
            )

    for b in blocked:
        brc = b.get("block_reason_code")
        if brc and not (b.get("block_reason_text") or "").strip():
            result.add(
                check_type="projection_blocked_missing_reason",
                severity="warning",
                message=f"Blocked course {b.get('course_code')} missing reason text (code={brc})",
                specialization=spec,
                curriculum_version=ver,
                student_id=sid,
                course_code=str(b.get("course_code") or ""),
            )


def parse_term_to_projection_constant(term: str) -> str:
    t = (term or "").strip().upper()
    if not t or t in {"ANY", "ALL"}:
        return ProjectionRun.TERM_ANY
    if "FALL" in t or " AUTUMN" in f" {t} ":
        return ProjectionRun.TERM_FALL
    if "SPRING" in t:
        return ProjectionRun.TERM_SPRING
    if "SUMMER" in t:
        return ProjectionRun.TERM_SUMMER
    return ProjectionRun.TERM_ANY


def write_csv(path: str, issues: list[PreflightIssue]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "check_type",
                "severity",
                "specialization",
                "curriculum_version",
                "student_id",
                "level",
                "course_code",
                "message",
            ],
        )
        w.writeheader()
        for i in issues:
            w.writerow(
                {
                    "check_type": i.check_type,
                    "severity": i.severity,
                    "specialization": i.specialization,
                    "curriculum_version": i.curriculum_version,
                    "student_id": i.student_id,
                    "level": i.level,
                    "course_code": i.course_code,
                    "message": i.message,
                }
            )


def summarize_counts(issues: list[PreflightIssue]) -> tuple[int, int, int]:
    fails = sum(1 for i in issues if i.severity == "fail")
    warns = sum(1 for i in issues if i.severity == "warning")
    infos = sum(1 for i in issues if i.severity == "info")
    return fails, warns, infos
