"""
Read-only Measurement Engine for The Observatory (Phase 1A).

Uses ``LeadershipCourseScope`` + ``get_course_queryset_for_scope`` only; does not
mutate workflows, audit logs, or any persisted state.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from django.db.models import Q, QuerySet

from apps.catalog.leadership_course_scope import (
    LeadershipCourseScope,
    LeadershipScopeType,
    get_course_queryset_for_scope,
    leadership_department_label_matches,
    leadership_unit_label_matches,
)
from apps.observatory.services.filter_context import (
    ObservatoryFilterContext,
    observatory_filter_context_for_measurement_snapshot,
)

from . import registry
from .scoring import (
    calibrated_overall_confidence,
    calibrated_overall_performance,
    confidence_minimum,
    coverage_mean,
)

# --- Result structures (JSON-serializable via ``to_jsonable``) -----------------


@dataclass
class MetricResult:
    key: str
    label: str
    pillar_key: str
    source: str
    numerator: float
    denominator: int
    score: float | None
    evidence_coverage: float
    confidence: str
    readiness: str
    limitations: tuple[str, ...] = ()
    raw_counts: dict[str, int | float] = field(default_factory=dict)

    def to_jsonable(self) -> dict[str, Any]:
        d = asdict(self)
        d["limitations"] = list(self.limitations)
        return d


@dataclass
class PillarResult:
    key: str
    label: str
    score: float | None
    evidence_coverage: float
    confidence: str
    metrics: list[MetricResult]
    limitations: tuple[str, ...] = ()
    status: str = "partial"

    def to_jsonable(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "score": self.score,
            "evidence_coverage": self.evidence_coverage,
            "confidence": self.confidence,
            "metrics": [m.to_jsonable() for m in self.metrics],
            "limitations": list(self.limitations),
            "status": self.status,
        }


@dataclass
class ObservatorySnapshot:
    snapshot_version: str
    scope_label: str
    scope_type: str
    generated_at: str
    overall_score: float | None
    overall_evidence_coverage: float
    overall_confidence: str
    pillars: list[PillarResult]
    warnings: tuple[str, ...] = ()
    missing_data: tuple[str, ...] = ()
    filter_context: dict[str, Any] | None = None

    def to_jsonable(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "snapshot_version": self.snapshot_version,
            "scope_label": self.scope_label,
            "scope_type": self.scope_type,
            "generated_at": self.generated_at,
            "overall_score": self.overall_score,
            "overall_evidence_coverage": self.overall_evidence_coverage,
            "overall_confidence": self.overall_confidence,
            "pillars": [p.to_jsonable() for p in self.pillars],
            "warnings": list(self.warnings),
            "missing_data": list(self.missing_data),
        }
        if self.filter_context is not None:
            d["filter_context"] = self.filter_context
        return d

    def to_json(self) -> str:
        return json.dumps(self.to_jsonable(), default=str)


SNAPSHOT_VERSION = "1.0.1"

# Pillars where certificate / catalog proxies must not read as mature measurement.
WEAK_PROXY_PILLARS = frozenset(
    {"research_knowledge", "industry_employability", "innovation_entrepreneurship"}
)


def _confidence_from_n(n: int) -> str:
    if n <= 0:
        return "low"
    if n < 3:
        return "low"
    if n < 10:
        return "medium"
    return "high"


def _ratio_metric(
    *,
    key: str,
    label: str,
    pillar_key: str,
    source: str,
    numerator: int,
    denominator: int,
    readiness: str,
    limitations: tuple[str, ...],
    raw_counts: dict[str, int | float],
) -> MetricResult:
    if denominator <= 0:
        return MetricResult(
            key=key,
            label=label,
            pillar_key=pillar_key,
            source=source,
            numerator=float(numerator),
            denominator=denominator,
            score=None,
            evidence_coverage=0.0,
            confidence="low",
            readiness=readiness,
            limitations=limitations + ("denominator_zero",),
            raw_counts=raw_counts,
        )
    ratio = max(0.0, min(1.0, numerator / denominator))
    if readiness in ("future_module_required", "not_instrumented"):
        ratio_score = None
        ev_cov = 0.0
        conf = "low"
    elif readiness == "partial_proxy":
        ratio_score = ratio
        conf = confidence_minimum([_confidence_from_n(denominator), "medium"])
        ev_cov = min(0.68, 0.48 + 0.02 * min(denominator, 10))
    else:
        ratio_score = ratio
        conf = _confidence_from_n(denominator)
        ev_cov = 1.0

    return MetricResult(
        key=key,
        label=label,
        pillar_key=pillar_key,
        source=source,
        numerator=float(numerator),
        denominator=denominator,
        score=ratio_score,
        evidence_coverage=ev_cov,
        confidence=conf,
        readiness=readiness,
        limitations=limitations,
        raw_counts=raw_counts,
    )


def _evidence_signal_ratio_metric(
    *,
    key: str,
    label: str,
    pillar_key: str,
    source: str,
    numerator: int,
    denominator: int,
    readiness: str,
    limitations: tuple[str, ...],
    raw_counts: dict[str, int | float],
) -> MetricResult:
    """
    Advisory CDP AI v3 ratio: visible share for evidence, ``score`` always None so pillar
    performance is not inflated by AI review presence or risk signals.
    """
    base_lims = limitations
    if denominator <= 0:
        return MetricResult(
            key=key,
            label=label,
            pillar_key=pillar_key,
            source=source,
            numerator=float(numerator),
            denominator=denominator,
            score=None,
            evidence_coverage=0.12 if numerator > 0 else 0.0,
            confidence="low",
            readiness=readiness,
            limitations=base_lims + ("denominator_zero",),
            raw_counts=raw_counts,
        )
    ev_cov = min(0.55, 0.22 + 0.03 * min(denominator, 12)) if numerator > 0 else 0.08
    return MetricResult(
        key=key,
        label=label,
        pillar_key=pillar_key,
        source=source,
        numerator=float(numerator),
        denominator=denominator,
        score=None,
        evidence_coverage=ev_cov,
        confidence=confidence_minimum([_confidence_from_n(denominator), "medium"]),
        readiness=readiness,
        limitations=base_lims,
        raw_counts=raw_counts,
    )


def _count_metric(
    *,
    key: str,
    label: str,
    pillar_key: str,
    source: str,
    numerator: int,
    readiness: str,
    limitations: tuple[str, ...],
    raw_counts: dict[str, int | float],
    evidence_coverage: float,
) -> MetricResult:
    """Volume / presence counts — performance ``score`` stays None (not a ratio)."""
    if numerator <= 0:
        return MetricResult(
            key=key,
            label=label,
            pillar_key=pillar_key,
            source=source,
            numerator=0.0,
            denominator=0,
            score=None,
            evidence_coverage=min(float(evidence_coverage), 0.18),
            confidence="low",
            readiness=readiness,
            limitations=limitations + ("zero_count_no_performance_denominator",),
            raw_counts=raw_counts,
        )
    return MetricResult(
        key=key,
        label=label,
        pillar_key=pillar_key,
        source=source,
        numerator=float(numerator),
        denominator=int(numerator),
        score=None,
        evidence_coverage=evidence_coverage,
        confidence=_confidence_from_n(numerator),
        readiness=readiness,
        limitations=limitations,
        raw_counts=raw_counts,
    )


def _future_metric(
    key: str,
    label: str,
    pillar_key: str,
    source: str,
    limitations: tuple[str, ...],
) -> MetricResult:
    return MetricResult(
        key=key,
        label=label,
        pillar_key=pillar_key,
        source=source,
        numerator=0.0,
        denominator=0,
        score=None,
        evidence_coverage=0.0,
        confidence="low",
        readiness="future_module_required",
        limitations=limitations,
        raw_counts={},
    )


def _courses_for_scope(scope: LeadershipCourseScope) -> QuerySet:
    return get_course_queryset_for_scope(scope)


def _course_codes_ids(qs: QuerySet) -> tuple[set[str], set[int]]:
    codes = set(qs.values_list("code", flat=True))
    ids = set(qs.values_list("pk", flat=True))
    return codes, ids


def _certificates_for_scope(scope: LeadershipCourseScope):
    from apps.certificates.models import CertificateRequest

    base = CertificateRequest.objects.all()
    st = scope.scope_type
    if st == LeadershipScopeType.NONE:
        return base.none()
    if st == LeadershipScopeType.GLOBAL:
        return base
    if st == LeadershipScopeType.UNIT:
        u = (scope.unit or "").strip()
        if not u:
            return base.none()
        ids = [
            pk
            for pk, snap in base.values_list("pk", "unit_snapshot")
            if leadership_unit_label_matches(u, snap or "")
        ]
        return base.filter(pk__in=ids)
    if st == LeadershipScopeType.DEPARTMENT:
        d = (scope.department or "").strip()
        if not d:
            return base.none()
        ids = [
            pk
            for pk, snap in base.values_list("pk", "department_snapshot")
            if leadership_department_label_matches(d, snap or "")
        ]
        return base.filter(pk__in=ids)
    # Branch / specialization / etc.: snapshots do not encode branch; avoid over-counting.
    return base.none()


def _operations_tasks_for_scope(scope: LeadershipCourseScope):
    from apps.academic_operations.models import OperationsTask

    qs = OperationsTask.objects.filter(is_active=True).exclude(status=OperationsTask.STATUS_CANCELLED)
    st = scope.scope_type
    if st == LeadershipScopeType.NONE:
        return qs.none()
    if st == LeadershipScopeType.GLOBAL:
        return qs
    if st == LeadershipScopeType.UNIT:
        u = (scope.unit or "").strip()
        if not u:
            return qs.none()
        return qs.filter(scope_type=OperationsTask.SCOPE_UNIT, target_unit__icontains=u[:128])
    if st == LeadershipScopeType.DEPARTMENT:
        d = (scope.department or "").strip()
        if not d:
            return qs.none()
        return qs.filter(
            scope_type=OperationsTask.SCOPE_DEPARTMENT,
            target_department__icontains=d[:128],
        )
    return qs.none()


def leadership_scope_from_observatory_filter_context(fc: ObservatoryFilterContext) -> LeadershipCourseScope:
    """Materialize ``LeadershipCourseScope`` from a preview ``ObservatoryFilterContext``."""
    try:
        st = LeadershipScopeType(str(fc.scope_type))
    except ValueError:
        st = LeadershipScopeType.NONE
    return LeadershipCourseScope(
        scope_type=st,
        branch=fc.branch,
        department=fc.department,
        unit=fc.unit,
        specialization=fc.specialization,
        display_label=fc.scope_label,
        warnings=tuple(fc.warnings),
        confidence="medium" if fc.warnings else "high",
        course_ids=tuple(fc.course_ids),
        course_codes=tuple(fc.course_codes),
    )


def _term_strict(tc) -> bool:
    return not tc.is_all_time and bool(tc.normalized_academic_year) and bool(tc.normalized_semester)


def _cdp_semester_variants(norm_sem: str) -> list[str]:
    if not norm_sem:
        return []
    m = {
        "Fall": ["Fall", "fall", "FALL", "S1", "Semester 1", "SEMESTER_1"],
        "Spring": ["Spring", "spring", "SPRING", "S2", "Semester 2", "SEMESTER_2"],
        "Summer": ["Summer", "summer", "SUMMER", "S3", "Semester 3", "SEMESTER_3"],
    }
    return m.get(norm_sem, [norm_sem])


def _apply_term_to_cdp_qs(
    qs: QuerySet,
    tc,
    *,
    academic_year_field: str = "academic_year",
    semester_field: str = "semester",
) -> tuple[QuerySet, tuple[str, ...]]:
    from apps.observatory.services.filter_context import ObservatoryTermContext

    if not isinstance(tc, ObservatoryTermContext):
        return qs, ()
    if tc.is_all_time:
        return qs, ()
    if not _term_strict(tc):
        return qs, ("observatory_filtered_cdp_term_partial_denominator_not_strictly_filtered",)
    nay, nsem = tc.normalized_academic_year, tc.normalized_semester
    variants = _cdp_semester_variants(nsem or "")
    ay_q = Q(**{f"{academic_year_field}__iexact": nay})
    if (tc.academic_year or "").strip():
        ay_q |= Q(**{f"{academic_year_field}__iexact": tc.academic_year.strip()})
    sem_q = Q()
    for v in variants:
        sem_q |= Q(**{f"{semester_field}__iexact": v})
    return qs.filter(ay_q & sem_q), ("observatory_filtered_term_window_applied_to_cdp",)


def _apply_term_to_exam_qs(qs: QuerySet, tc) -> tuple[QuerySet, tuple[str, ...]]:
    return _apply_term_to_cdp_qs(qs, tc)


def _apply_term_to_final_results_qs(qs: QuerySet, tc) -> tuple[QuerySet, tuple[str, ...]]:
    return _apply_term_to_cdp_qs(qs, tc)


def _apply_term_to_certificate_qs(qs: QuerySet, tc) -> tuple[QuerySet, tuple[str, ...]]:
    from apps.observatory.services.filter_context import ObservatoryTermContext

    if not isinstance(tc, ObservatoryTermContext):
        return qs, ()
    if tc.is_all_time:
        return qs, ()
    if not _term_strict(tc):
        return qs, ("observatory_filtered_certificate_term_partial_denominator_not_strictly_filtered",)
    nay = tc.normalized_academic_year
    nsem = tc.normalized_semester
    variants = []
    for s in _cdp_semester_variants(nsem or ""):
        variants.append(s)
        variants.append(s.upper())
    if nsem == "Fall":
        variants.extend(["SEMESTER_1", "SEMESTER_1"])
    elif nsem == "Spring":
        variants.extend(["SEMESTER_2"])
    elif nsem == "Summer":
        variants.extend(["SUMMER", "SEMESTER_3"])
    variants = list(dict.fromkeys(variants))
    ay_q = Q(academic_year__iexact=nay)
    if (tc.academic_year or "").strip():
        ay_q |= Q(academic_year__iexact=tc.academic_year.strip())
    sem_q = Q()
    for v in variants:
        if v:
            sem_q |= Q(semester__iexact=v)
    return qs.filter(ay_q & sem_q), ("observatory_filtered_term_window_applied_to_certificates",)


def _operations_tasks_matching_term(qs: QuerySet, tc, *, cap: int = 2000) -> tuple[int, int, tuple[str, ...]]:
    """Return (total_matched, done_matched, limitations) using generation metadata only."""
    from apps.observatory.services.filter_context import extract_academic_operations_term_metadata
    from apps.observatory.services.filter_context import ObservatoryTermContext
    from apps.catalog.term_sequence import normalize_term_label

    if not isinstance(tc, ObservatoryTermContext) or tc.is_all_time or not _term_strict(tc):
        total = qs.count()
        return total, qs.filter(status="done").count(), ()
    want = normalize_term_label(tc.canonical_term_label) if tc.canonical_term_label else ""
    y4 = (tc.normalized_academic_year or "")[:4]
    matched = 0
    done_m = 0
    lims: list[str] = []
    for t in qs[:cap]:
        meta = extract_academic_operations_term_metadata(t)
        if not meta.catalog_normalized_term_label:
            continue
        ok = False
        if want and meta.catalog_normalized_term_label == want:
            ok = True
        elif y4 and y4 in (meta.academic_term_label or ""):
            ok = True
        if ok:
            matched += 1
            if getattr(t, "status", None) == "done":
                done_m += 1
    if qs.count() > cap:
        lims.append("observatory_filtered_academic_ops_term_match_capped_at_2000")
    if matched == 0 and qs.count() > 0:
        lims.append("observatory_filtered_academic_ops_no_tasks_matched_term_metadata")
    return matched, done_m, tuple(lims)


def _compute_teaching_learning(
    codes: set[str],
    ids: set[int],
    scope: LeadershipCourseScope,
    fc: ObservatoryFilterContext | None = None,
) -> list[MetricResult]:
    from apps.advising.models import AdvisingStudentProfile, StudentCurrentRegistration
    from apps.cdp_builder.models import CDPDocument
    from apps.course_audit.models import CourseAuditRequest
    from apps.exam_moderation.models import ExamModerationRequest
    from apps.final_results.models import FinalResultsOffering

    tc = fc.term_context if fc is not None else None
    all_time = tc is None or tc.is_all_time
    strict_term = bool(tc and _term_strict(tc))

    metrics: list[MetricResult] = []
    if not codes:
        metrics.append(
            _ratio_metric(
                key="tl_cdp_approved_share",
                label="CDP approved share (scoped courses)",
                pillar_key="teaching_learning",
                source="cdp_builder.CDPDocument",
                numerator=0,
                denominator=0,
                readiness="partial_proxy",
                limitations=("no_courses_in_scope",),
                raw_counts={"cdp_total": 0, "cdp_approved": 0},
            )
        )
    else:
        cdp_qs = CDPDocument.objects.filter(course_code__in=codes)
        cdp_term_lims: tuple[str, ...] = ()
        if fc is not None and not all_time:
            cdp_qs, cdp_term_lims = _apply_term_to_cdp_qs(cdp_qs, tc)
        total = cdp_qs.count()
        approved = cdp_qs.filter(status="APPROVED").count()
        base_lims: tuple[str, ...] = () if total else ("no_cdp_rows_for_scoped_course_codes",)
        metrics.append(
            _ratio_metric(
                key="tl_cdp_approved_share",
                label="CDP approved share (scoped courses)",
                pillar_key="teaching_learning",
                source="cdp_builder.CDPDocument",
                numerator=approved,
                denominator=total,
                readiness="ready_now" if total else "partial_proxy",
                limitations=base_lims + cdp_term_lims,
                raw_counts={"cdp_total": total, "cdp_approved": approved},
            )
        )

    if not codes:
        em_total = em_appr = 0
        em_term_lims: tuple[str, ...] = ()
    else:
        em_qs = ExamModerationRequest.objects.filter(course_code__in=codes).exclude(status="CANCELLED")
        em_term_lims = ()
        if fc is not None and not all_time:
            em_qs, em_term_lims = _apply_term_to_exam_qs(em_qs, tc)
        em_total = em_qs.count()
        em_appr = em_qs.filter(status="MODERATION_APPROVED").count()
    metrics.append(
        _ratio_metric(
            key="tl_exam_moderation_approved_share",
            label="Exam moderation approved share (non-cancelled)",
            pillar_key="teaching_learning",
            source="exam_moderation.ExamModerationRequest",
            numerator=em_appr,
            denominator=em_total,
            readiness="ready_now" if em_total else "partial_proxy",
            limitations=(() if em_total else ("no_exam_moderation_requests_for_scope",)) + em_term_lims,
            raw_counts={"exam_total": em_total, "exam_approved": em_appr},
        )
    )

    if not ids:
        ca_total = ca_done = 0
        ca_term_lims: tuple[str, ...] = ()
    else:
        ca_qs = CourseAuditRequest.objects.filter(course_id__in=ids, is_deleted=False)
        ca_term_lims = ()
        if fc is not None and not all_time:
            if strict_term and tc is not None:
                nay = tc.normalized_academic_year
                variants = _cdp_semester_variants(tc.normalized_semester or "")
                sem_q = Q()
                for v in variants:
                    sem_q |= Q(cdp_document__semester__iexact=v)
                ay_q = Q(cdp_document__academic_year__iexact=nay)
                if (tc.academic_year or "").strip():
                    ay_q |= Q(cdp_document__academic_year__iexact=tc.academic_year.strip())
                ca_qs = ca_qs.filter(cdp_document__isnull=False).filter(ay_q).filter(sem_q)
                ca_term_lims = (
                    "observatory_filtered_course_audit_strict_term_linked_cdp_only",
                )
            else:
                ca_term_lims = (
                    "observatory_filtered_course_audit_term_partial_denominator_not_strictly_term_filtered",
                )
        ca_total = ca_qs.count()
        ca_done = ca_qs.filter(status="COMPLETED").count()
    metrics.append(
        _ratio_metric(
            key="tl_course_audit_completed_share",
            label="Course audit completed share",
            pillar_key="teaching_learning",
            source="course_audit.CourseAuditRequest",
            numerator=ca_done,
            denominator=ca_total,
            readiness="ready_now" if ca_total else "partial_proxy",
            limitations=(() if ca_total else ("no_course_audit_requests_for_scope",)) + ca_term_lims,
            raw_counts={"audit_total": ca_total, "audit_completed": ca_done},
        )
    )

    if not ids:
        fr_total = fr_appr = 0
        fr_term_lims: tuple[str, ...] = ()
    else:
        fr_qs = FinalResultsOffering.objects.filter(course_id__in=ids)
        fr_term_lims = ()
        if fc is not None and not all_time:
            fr_qs, fr_term_lims = _apply_term_to_final_results_qs(fr_qs, tc)
        fr_total = fr_qs.count()
        fr_appr = fr_qs.filter(approval_status=FinalResultsOffering.APPROVAL_APPROVED).count()
    metrics.append(
        _ratio_metric(
            key="tl_grade_analysis_approved_share",
            label="Course Grade Analysis HoU-approved share",
            pillar_key="teaching_learning",
            source="final_results.FinalResultsOffering",
            numerator=fr_appr,
            denominator=fr_total,
            readiness="ready_now" if fr_total else "partial_proxy",
            limitations=(
                "denominator_is_offerings_not_policy_expected_courses",
            )
            + fr_term_lims,
            raw_counts={"offerings_total": fr_total, "offerings_approved": fr_appr},
        )
    )

    adv_term_lims: tuple[str, ...] = (
        "scoped_via_current_registration_course_codes_not_full_advising_cohort",
    )
    if not codes:
        adv_denom = adv_num = 0
    else:
        reg_qs = StudentCurrentRegistration.objects.filter(course_code__in=codes)
        if fc is not None and not all_time and tc is not None:
            if strict_term:
                y4 = (tc.normalized_academic_year or "")[:4]
                if y4:
                    reg_qs = reg_qs.filter(term_label__icontains=y4)
                ns = tc.normalized_semester or ""
                sem_q = Q()
                if ns == "Fall":
                    sem_q = (
                        Q(term_label__icontains="Fall")
                        | Q(term_label__icontains="Semester 1")
                        | Q(term_label__icontains="S1")
                        | Q(term_label__icontains="SEMESTER_1")
                    )
                elif ns == "Spring":
                    sem_q = (
                        Q(term_label__icontains="Spring")
                        | Q(term_label__icontains="Semester 2")
                        | Q(term_label__icontains="S2")
                        | Q(term_label__icontains="SEMESTER_2")
                    )
                elif ns == "Summer":
                    sem_q = (
                        Q(term_label__icontains="Summer")
                        | Q(term_label__icontains="Semester 3")
                        | Q(term_label__icontains="S3")
                        | Q(term_label__icontains="SUMMER")
                        | Q(term_label__icontains="SEMESTER_3")
                    )
                if sem_q:
                    reg_qs = reg_qs.filter(sem_q)
                adv_term_lims = adv_term_lims + (
                    "observatory_filtered_advising_term_loose_label_match_partial_cohort",
                )
            else:
                adv_term_lims = adv_term_lims + (
                    "observatory_filtered_advising_term_partial_denominator_unfiltered",
                )
        prof_ids = reg_qs.values_list("profile_id", flat=True).distinct()
        prof_qs = AdvisingStudentProfile.objects.filter(pk__in=prof_ids)
        adv_denom = prof_qs.count()
        adv_num = prof_qs.filter(analysis_status="READY").count()
    metrics.append(
        _ratio_metric(
            key="tl_advising_analysis_ready_share",
            label="Advising profiles analysis-ready (scoped course registrations)",
            pillar_key="teaching_learning",
            source="advising.AdvisingStudentProfile",
            numerator=adv_num,
            denominator=adv_denom,
            readiness="partial_proxy",
            limitations=adv_term_lims,
            raw_counts={"profiles_in_scope": adv_denom, "profiles_ready": adv_num},
        )
    )

    op_qs = _operations_tasks_for_scope(scope)
    op_lim_extra: tuple[str, ...] = ()
    if fc is not None and not all_time and tc is not None:
        if strict_term:
            op_total, op_done, op_meta_lims = _operations_tasks_matching_term(op_qs, tc)
            op_lim_extra = op_meta_lims
        else:
            op_total = op_qs.count()
            op_done = op_qs.filter(status="done").count()
            op_lim_extra = (
                "observatory_filtered_academic_operations_term_partial_denominator_unfiltered",
            )
    else:
        op_total = op_qs.count()
        op_done = op_qs.filter(status="done").count()

    metrics.append(
        _ratio_metric(
            key="tl_academic_operations_done_share",
            label="Academic operations tasks completed (non-cancelled, active)",
            pillar_key="teaching_learning",
            source="academic_operations.OperationsTask",
            numerator=op_done,
            denominator=op_total,
            readiness="partial_proxy",
            limitations=(
                "tasks_are_operational_signals_not_learning_outcomes",
                "unit_department_match_is_icontains_for_non_global_scope",
            )
            + op_lim_extra,
            raw_counts={"tasks_total": op_total, "tasks_done": op_done},
        )
    )

    if codes:
        cdp_qs_for_ai = CDPDocument.objects.filter(course_code__in=codes)
        if fc is not None and not all_time:
            cdp_qs_for_ai, ai_term_lims = _apply_term_to_cdp_qs(cdp_qs_for_ai, tc)
        else:
            ai_term_lims = ()
        metrics.extend(_compute_cdp_ai_v3_teaching_metrics(cdp_qs_for_ai, limitations_extra=ai_term_lims))

    if ids:
        ca_ai_qs = CourseAuditRequest.objects.filter(course_id__in=ids, is_deleted=False)
        approved_codes: set[str] = set()
        if codes:
            approved_codes = set(
                CDPDocument.objects.filter(course_code__in=codes, status="APPROVED").values_list(
                    "course_code", flat=True
                )
            )
        metrics.extend(
            _compute_course_audit_ai_teaching_metrics(
                ca_ai_qs,
                scoped_course_ids=ids,
                approved_cdp_course_codes=approved_codes,
            )
        )

    if codes:
        from apps.observatory.services.advising_evidence import scoped_advising_profiles

        metrics.extend(
            _compute_advising_evidence_teaching_metrics(scoped_advising_profiles(course_codes=codes))
        )

    return metrics


def _compute_cdp_ai_v3_teaching_metrics(
    cdp_qs: QuerySet,
    *,
    limitations_extra: tuple[str, ...] = (),
) -> list[MetricResult]:
    from apps.observatory.services.cdp_ai_evidence import (
        CDP_AI_BASE_LIMITATIONS,
        APPROVER_DENOM_LIMITATION,
        build_evidence_summary,
    )

    summary = build_evidence_summary(cdp_qs)
    lims = CDP_AI_BASE_LIMITATIONS + limitations_extra
    denom_all = summary.denominator_total
    denom_approver = summary.denominator_approval_eligible
    approver_lims = lims + (APPROVER_DENOM_LIMITATION,)

    def _sig(
        key: str,
        label: str,
        num: int,
        den: int,
        *,
        extra_lims: tuple[str, ...] = (),
        raw: dict[str, int | float] | None = None,
    ) -> MetricResult:
        return _evidence_signal_ratio_metric(
            key=key,
            label=label,
            pillar_key="teaching_learning",
            source="cdp_builder.CDPAIReviewJob",
            numerator=num,
            denominator=den,
            readiness="evidence_signal",
            limitations=extra_lims,
            raw_counts=raw or {"numerator": num, "denominator": den},
        )

    out: list[MetricResult] = [
        _sig(
            "tl_cdp_ai_v3_creator_review_coverage",
            "CDPs with completed creator AI review (v3)",
            summary.creator_coverage,
            denom_all,
            raw={
                "cdp_total": denom_all,
                "cdp_with_creator_v3": summary.creator_coverage,
            },
        ),
        _sig(
            "tl_cdp_ai_v3_approver_review_coverage",
            "CDPs with completed approver AI review (v3)",
            summary.approver_coverage,
            denom_approver if denom_approver else denom_all,
            extra_lims=approver_lims
            if denom_approver
            else approver_lims + ("cdp_ai_v3_no_approval_eligible_cdps_in_scope",),
            raw={
                "cdp_approval_eligible": denom_approver,
                "cdp_with_approver_v3": summary.approver_coverage,
            },
        ),
        _sig(
            "tl_cdp_ai_v3_any_review_coverage",
            "CDPs with any completed v3 AI review",
            summary.any_coverage,
            denom_all,
            raw={"cdp_with_any_v3": summary.any_coverage, "cdp_total": denom_all},
        ),
        _sig(
            "tl_cdp_ai_v3_both_reviews_coverage",
            "CDPs with both creator and approver v3 AI reviews",
            summary.both_coverage,
            denom_all,
            raw={"cdp_with_both_v3": summary.both_coverage},
        ),
        _sig(
            "tl_cdp_ai_v3_no_review_share",
            "CDPs without v3 AI review evidence",
            summary.no_review,
            denom_all,
            raw={"cdp_without_v3": summary.no_review},
        ),
        _sig(
            "tl_cdp_ai_v3_high_creator_priority_share",
            "CDPs with creator AI high improvement priority",
            summary.high_creator_priority,
            summary.creator_coverage if summary.creator_coverage else denom_all,
            extra_lims=lims + ("cdp_ai_v3_risk_denominator_cdps_with_creator_v3",),
            raw={"cdp_creator_high_priority": summary.high_creator_priority},
        ),
        _sig(
            "tl_cdp_ai_v3_approver_high_risk_share",
            "CDPs with approver AI high risk level",
            summary.approver_high_risk,
            summary.approver_coverage if summary.approver_coverage else denom_approver or denom_all,
            extra_lims=approver_lims + ("cdp_ai_v3_risk_denominator_cdps_with_approver_v3",),
            raw={"cdp_approver_high_risk": summary.approver_high_risk},
        ),
        _sig(
            "tl_cdp_ai_v3_return_recommended_share",
            "CDPs with AI return-for-revision recommendation",
            summary.return_recommended,
            summary.approver_coverage if summary.approver_coverage else denom_approver or denom_all,
            extra_lims=approver_lims,
            raw={"cdp_return_recommended": summary.return_recommended},
        ),
        _sig(
            "tl_cdp_ai_v3_critical_findings_share",
            "CDPs with approver AI critical findings",
            summary.critical_findings,
            summary.approver_coverage if summary.approver_coverage else denom_approver or denom_all,
            extra_lims=approver_lims,
            raw={"cdp_with_critical_findings": summary.critical_findings},
        ),
        _sig(
            "tl_cdp_ai_v3_priority_weekly_rows_share",
            "CDPs with AI priority weekly rows flagged",
            summary.priority_weekly_rows,
            summary.any_coverage if summary.any_coverage else denom_all,
            raw={"cdp_priority_weekly_rows": summary.priority_weekly_rows},
        ),
        _sig(
            "tl_cdp_ai_v3_clo_ga_nonpass_share",
            "CDPs with AI CLO/GA checklist not pass",
            summary.clo_ga_nonpass,
            summary.any_coverage if summary.any_coverage else denom_all,
            raw={"cdp_clo_ga_nonpass": summary.clo_ga_nonpass},
        ),
        _sig(
            "tl_cdp_ai_v3_practical_evidence_gap_share",
            "CDPs with AI practical evidence gap signal",
            summary.practical_gap,
            summary.any_coverage if summary.any_coverage else denom_all,
            raw={"cdp_practical_gap": summary.practical_gap},
        ),
        _sig(
            "tl_cdp_ai_v3_assessment_alignment_gap_share",
            "CDPs with AI assessment alignment gap signal",
            summary.assessment_gap,
            summary.any_coverage if summary.any_coverage else denom_all,
            raw={"cdp_assessment_gap": summary.assessment_gap},
        ),
        _sig(
            "tl_cdp_ai_v3_resource_suitability_gap_share",
            "CDPs with AI resource suitability gap signal",
            summary.resource_gap,
            summary.any_coverage if summary.any_coverage else denom_all,
            raw={"cdp_resource_gap": summary.resource_gap},
        ),
    ]
    return out


def _compute_course_audit_ai_teaching_metrics(
    audit_qs: QuerySet,
    *,
    scoped_course_ids: set[int],
    approved_cdp_course_codes: set[str],
) -> list[MetricResult]:
    from apps.observatory.services.course_audit_ai_evidence import (
        COURSE_AUDIT_AI_BASE_LIMITATIONS,
        build_evidence_summary,
    )

    summary = build_evidence_summary(
        audit_qs,
        scoped_course_ids=scoped_course_ids,
        approved_cdp_course_codes=approved_cdp_course_codes,
    )
    lims = COURSE_AUDIT_AI_BASE_LIMITATIONS
    denom_courses = summary.denominator_courses
    denom_audited = summary.ai_audited_requests

    def _sig(
        key: str,
        label: str,
        num: int,
        den: int,
        *,
        extra_lims: tuple[str, ...] = (),
        raw: dict[str, int | float] | None = None,
    ) -> MetricResult:
        return _evidence_signal_ratio_metric(
            key=key,
            label=label,
            pillar_key="teaching_learning",
            source="course_audit.CourseAuditRequest",
            numerator=num,
            denominator=den,
            readiness="evidence_signal",
            limitations=lims + extra_lims,
            raw_counts=raw or {"numerator": num, "denominator": den},
        )

    gap_denom = denom_audited if denom_audited else denom_courses
    gap_lims = (
        ("course_audit_ai_gap_denominator_ai_audited_requests",)
        if denom_audited
        else ("course_audit_ai_gap_denominator_no_ai_audited_requests_fallback_courses",)
    )

    return [
        _sig(
            "tl_course_audit_ai_completed_share",
            "Scoped courses with completed Course Audit AI evidence",
            summary.courses_with_ai_audit,
            denom_courses,
            extra_lims=("course_audit_ai_completed_denominator_courses_with_audit_or_approved_cdp",),
            raw={
                "courses_with_ai_audit": summary.courses_with_ai_audit,
                "denominator_courses": denom_courses,
                "ai_audited_requests": denom_audited,
            },
        ),
        _sig(
            "tl_course_audit_ai_pc_coverage_below_share",
            "AI-audited handouts with PC coverage vs outcomes below",
            summary.pc_coverage_below,
            gap_denom,
            extra_lims=gap_lims,
            raw={"pc_coverage_below": summary.pc_coverage_below},
        ),
        _sig(
            "tl_course_audit_ai_pc_innovation_below_share",
            "AI-audited handouts with PC innovative methods below",
            summary.pc_innovation_below,
            gap_denom,
            extra_lims=gap_lims,
            raw={"pc_innovation_below": summary.pc_innovation_below},
        ),
        _sig(
            "tl_course_audit_ai_pc_sequence_below_share",
            "AI-audited handouts with PC logical sequence below",
            summary.pc_sequence_below,
            gap_denom,
            extra_lims=gap_lims,
            raw={"pc_sequence_below": summary.pc_sequence_below},
        ),
        _sig(
            "tl_course_audit_ai_cc_template_gap_share",
            "AI-audited handouts with CC template utilization gap",
            summary.cc_template_gap,
            gap_denom,
            extra_lims=gap_lims,
            raw={"cc_template_gap": summary.cc_template_gap},
        ),
        _sig(
            "tl_course_audit_ai_cc_outcomes_per_chapter_gap_share",
            "AI-audited handouts with CC outcomes-per-chapter gap",
            summary.cc_outcomes_gap,
            gap_denom,
            extra_lims=gap_lims,
            raw={"cc_outcomes_gap": summary.cc_outcomes_gap},
        ),
        _sig(
            "tl_course_audit_ai_cc_caption_gap_share",
            "AI-audited handouts with CC captions gap",
            summary.cc_caption_gap,
            gap_denom,
            extra_lims=gap_lims,
            raw={"cc_caption_gap": summary.cc_caption_gap},
        ),
        _sig(
            "tl_course_audit_ai_cc_organization_gap_share",
            "AI-audited handouts with CC organization gap",
            summary.cc_organization_gap,
            gap_denom,
            extra_lims=gap_lims,
            raw={"cc_organization_gap": summary.cc_organization_gap},
        ),
        _sig(
            "tl_course_audit_ai_cc_linguistic_clarity_gap_share",
            "AI-audited handouts with CC linguistic clarity gap",
            summary.cc_linguistic_gap,
            gap_denom,
            extra_lims=gap_lims,
            raw={"cc_linguistic_gap": summary.cc_linguistic_gap},
        ),
        _sig(
            "tl_course_audit_ai_cc_references_gap_share",
            "AI-audited handouts with CC citation or references gap",
            summary.cc_references_gap,
            gap_denom,
            extra_lims=gap_lims,
            raw={"cc_references_gap": summary.cc_references_gap},
        ),
        _sig(
            "tl_course_audit_ai_any_major_gap_share",
            "AI-audited handouts with any major PC/CC gap signal",
            summary.any_major_gap,
            gap_denom,
            extra_lims=gap_lims,
            raw={"any_major_gap": summary.any_major_gap},
        ),
    ]


def _compute_advising_evidence_teaching_metrics(
    profile_qs: QuerySet,
) -> list[MetricResult]:
    from apps.observatory.services.advising_evidence import (
        ADVISING_BASE_LIMITATIONS,
        build_evidence_summary,
    )

    summary = build_evidence_summary(profile_qs)
    lims = ADVISING_BASE_LIMITATIONS
    denom = summary.total_profiles
    transcript_denom = summary.profiles_with_transcript if summary.profiles_with_transcript else denom
    ai_denom = summary.ai_analysis_completed + summary.ai_analysis_failed
    if not ai_denom:
        ai_denom = transcript_denom

    def _sig(
        key: str,
        label: str,
        num: int,
        den: int,
        *,
        extra_lims: tuple[str, ...] = (),
        raw: dict[str, int | float] | None = None,
    ) -> MetricResult:
        return _evidence_signal_ratio_metric(
            key=key,
            label=label,
            pillar_key="teaching_learning",
            source="advising.AdvisingStudentProfile",
            numerator=num,
            denominator=den,
            readiness="evidence_signal",
            limitations=lims + extra_lims,
            raw_counts=raw or {"numerator": num, "denominator": den},
        )

    risk_denom = denom if denom else 1
    risk_lims = (
        ("advising_risk_denominator_scoped_profiles",)
        if denom
        else ("advising_risk_denominator_no_profiles_in_scope",)
    )

    return [
        _sig(
            "tl_advising_profiles_covered_share",
            "Advising profiles with transcript evidence in scope",
            summary.profiles_with_transcript,
            denom,
            extra_lims=("advising_profiles_covered_denominator_scoped_registrations",),
            raw={
                "profiles_with_transcript": summary.profiles_with_transcript,
                "profiles_total": denom,
            },
        ),
        _sig(
            "tl_advising_ai_completed_share",
            "Advising profiles with completed AI analysis",
            summary.ai_analysis_completed,
            ai_denom if ai_denom else transcript_denom,
            extra_lims=("advising_ai_completed_denominator_profiles_with_ai_activity",),
            raw={"ai_analysis_completed": summary.ai_analysis_completed},
        ),
        _sig(
            "tl_advising_ai_failed_share",
            "Advising profiles with failed AI analysis",
            summary.ai_analysis_failed,
            ai_denom if ai_denom else transcript_denom,
            extra_lims=("advising_ai_failed_denominator_profiles_with_ai_activity",),
            raw={"ai_analysis_failed": summary.ai_analysis_failed},
        ),
        _sig(
            "tl_advising_probation_risk_share",
            "Advising profiles with probation risk signal",
            summary.probation_risk,
            risk_denom,
            extra_lims=risk_lims,
            raw={"probation_risk": summary.probation_risk},
        ),
        _sig(
            "tl_advising_progression_warning_share",
            "Advising profiles with progression or English warning signal",
            summary.progression_warning,
            risk_denom,
            extra_lims=risk_lims,
            raw={"progression_warning": summary.progression_warning},
        ),
        _sig(
            "tl_advising_level_mixing_warning_share",
            "Advising profiles with level-mixing warning signal",
            summary.level_mixing_warning,
            risk_denom,
            extra_lims=risk_lims,
            raw={"level_mixing_warning": summary.level_mixing_warning},
        ),
        _sig(
            "tl_advising_study_duration_warning_share",
            "Advising profiles with study-duration warning signal",
            summary.study_duration_warning,
            risk_denom,
            extra_lims=risk_lims,
            raw={"study_duration_warning": summary.study_duration_warning},
        ),
        _sig(
            "tl_advising_repeat_failure_risk_share",
            "Advising profiles with repeat or failure risk signal",
            summary.repeat_failure_risk,
            risk_denom,
            extra_lims=risk_lims,
            raw={"repeat_failure_risk": summary.repeat_failure_risk},
        ),
        _sig(
            "tl_advising_missing_timetable_share",
            "Advising profiles missing current timetable registration evidence",
            summary.missing_timetable_evidence,
            transcript_denom if transcript_denom else denom,
            extra_lims=(
                "advising_missing_timetable_counts_evidence_gap_only",
                "advising_timetable_optional_for_ojt_or_inactive_cases",
            ),
            raw={"missing_timetable_evidence": summary.missing_timetable_evidence},
        ),
        _sig(
            "tl_advising_any_academic_risk_share",
            "Advising profiles with any academic risk signal",
            summary.any_academic_risk,
            risk_denom,
            extra_lims=risk_lims,
            raw={"any_academic_risk": summary.any_academic_risk},
        ),
    ]


def _compute_research(certs_qs: QuerySet) -> list[MetricResult]:
    from apps.certificates.models import CertificateRequest

    metrics = [
        _future_metric(
            key="rs_research_index_future",
            label="Research activity index",
            pillar_key="research_knowledge",
            source="—",
            limitations=("no_dedicated_research_portfolio_module",),
        )
    ]
    guest = certs_qs.filter(category=CertificateRequest.Category.GUEST_SPEAKER).count()
    seminar = certs_qs.filter(category=CertificateRequest.Category.SEMINAR_SPEAKER).count()
    metrics.append(
        _count_metric(
            key="rs_cert_seminar_guest_proxy_count",
            label="Guest / seminar speaker certificates (weak proxy)",
            pillar_key="research_knowledge",
            source="certificates.CertificateRequest",
            numerator=guest + seminar,
            readiness="partial_proxy",
            limitations=("certificates_measure_recognition_not_scholarly_output",),
            raw_counts={"guest_speaker": guest, "seminar_speaker": seminar},
            evidence_coverage=0.35,
        )
    )
    return metrics


def _compute_industry(courses_qs: QuerySet, certs_qs: QuerySet) -> list[MetricResult]:
    from apps.catalog.models import Course
    from apps.certificates.models import CertificateRequest

    iv = certs_qs.filter(category=CertificateRequest.Category.INDUSTRY_VISIT).count()
    sp = certs_qs.filter(category=CertificateRequest.Category.SPONSORSHIP).count()
    metrics = [
        _count_metric(
            key="ie_industry_visit_cert_count",
            label="Industry visit / company support certificates",
            pillar_key="industry_employability",
            source="certificates.CertificateRequest",
            numerator=iv,
            readiness="partial_proxy",
            limitations=("sparse_self_selected_requests",),
            raw_counts={"industry_visit": iv},
            evidence_coverage=0.4 if iv else 0.15,
        ),
        _count_metric(
            key="ie_sponsorship_cert_count",
            label="Sponsorship / event support certificates",
            pillar_key="industry_employability",
            source="certificates.CertificateRequest",
            numerator=sp,
            readiness="partial_proxy",
            limitations=("sparse_self_selected_requests",),
            raw_counts={"sponsorship": sp},
            evidence_coverage=0.4 if sp else 0.15,
        ),
    ]
    total_c = courses_qs.count()
    if total_c <= 0:
        ho = hy = 0
    else:
        ho = courses_qs.exclude(course_delivery_mode__isnull=True).exclude(course_delivery_mode="").count()
        hy = courses_qs.filter(
            course_delivery_mode__in=[
                Course.CourseDeliveryMode.HYBRID,
                Course.CourseDeliveryMode.ONLINE,
            ],
        ).count()
    metrics.append(
        _ratio_metric(
            key="ie_course_delivery_hybrid_online_share",
            label="Catalog courses with hybrid or online delivery mode (scoped)",
            pillar_key="industry_employability",
            source="catalog.Course.course_delivery_mode",
            numerator=hy,
            denominator=total_c,
            readiness="partial_proxy",
            limitations=("optional_field_may_be_sparse",),
            raw_counts={
                "courses_active_in_scope": total_c,
                "courses_with_delivery_mode_set": ho,
                "hybrid_or_online": hy,
            },
        )
    )
    metrics.append(
        _future_metric(
            key="ie_employability_future",
            label="Graduate outcomes / placement",
            pillar_key="industry_employability",
            source="—",
            limitations=("no_employability_module",),
        )
    )
    return metrics


def _compute_innovation(certs_qs: QuerySet) -> list[MetricResult]:
    from apps.certificates.models import CertificateRequest

    ex = certs_qs.filter(category=CertificateRequest.Category.PROJECT_EXHIBITION).count()
    bp = certs_qs.filter(category=CertificateRequest.Category.BEST_PROJECT).count()
    eo = certs_qs.filter(category=CertificateRequest.Category.EVENT_ORGANIZATION).count()
    total_proxy = ex + bp + eo
    metrics = [
        _count_metric(
            key="in_cert_innovation_proxy_count",
            label="Innovation-related certificate categories (exhibition / best project / event org.)",
            pillar_key="innovation_entrepreneurship",
            source="certificates.CertificateRequest",
            numerator=total_proxy,
            readiness="partial_proxy",
            limitations=("weak_proxy_not_competition_pipeline",),
            raw_counts={"project_exhibition": ex, "best_project": bp, "event_organization": eo},
            evidence_coverage=0.3 if total_proxy else 0.1,
        ),
        _future_metric(
            key="in_competition_pipeline_future",
            label="Student competition / innovation pipeline",
            pillar_key="innovation_entrepreneurship",
            source="—",
            limitations=("no_dedicated_innovation_module",),
        ),
    ]
    return metrics


def _compute_recognition(
    certs_qs: QuerySet,
    codes: set[str],
    fc: ObservatoryFilterContext | None = None,
) -> list[MetricResult]:
    from apps.cdp_builder.models import CDPAIApprovalReview

    total = certs_qs.count()
    done = certs_qs.filter(status="COMPLETED").count()
    returned = certs_qs.filter(
        Q(status="RETURNED_BY_HOU") | Q(status="RETURNED_BY_HOD"),
    ).count()
    non_cancel = certs_qs.exclude(status="CANCELLED").count()
    ext = certs_qs.exclude(external_organization__isnull=True).exclude(external_organization="").count()

    metrics = [
        _ratio_metric(
            key="rec_cert_completed_share",
            label="Certificates completed share (non-cancelled denominator)",
            pillar_key="recognition_visibility",
            source="certificates.CertificateRequest",
            numerator=done,
            denominator=non_cancel if non_cancel else total,
            readiness="ready_now" if total else "partial_proxy",
            limitations=()
            if total
            else ("no_certificate_requests_in_scope",),
            raw_counts={"certificates_total": total, "completed": done, "non_cancelled": non_cancel},
        ),
    ]
    metrics.append(
        _ratio_metric(
            key="rec_cert_returned_share",
            label="Certificates returned by HoU or HoD (of non-cancelled)",
            pillar_key="recognition_visibility",
            source="certificates.CertificateRequest",
            numerator=returned,
            denominator=non_cancel if non_cancel else 0,
            readiness="partial_proxy",
            limitations=("small_n_noisy",),
            raw_counts={"returned": returned},
        )
    )
    metrics.append(
        _ratio_metric(
            key="rec_cert_external_org_share",
            label="Certificates with external organisation text present",
            pillar_key="recognition_visibility",
            source="certificates.CertificateRequest",
            numerator=ext,
            denominator=total,
            readiness="partial_proxy",
            limitations=("free_text_not_validated",),
            raw_counts={"with_external_org": ext},
        )
    )

    if not codes:
        ai_n = 0
    else:
        ai_qs = CDPAIApprovalReview.objects.filter(cdp_document__course_code__in=codes)
        if fc is not None and fc.term_context and not fc.term_context.is_all_time:
            tc = fc.term_context
            if _term_strict(tc):
                ai_qs, _ = _apply_term_to_cdp_qs(
                    ai_qs,
                    tc,
                    academic_year_field="cdp_document__academic_year",
                    semester_field="cdp_document__semester",
                )
        ai_n = ai_qs.count()
    metrics.append(
        _count_metric(
            key="rec_cdp_ai_review_count",
            label="CDP AI approval reviews recorded (scoped courses)",
            pillar_key="recognition_visibility",
            source="cdp_builder.CDPAIApprovalReview",
            numerator=ai_n,
            readiness="partial_proxy",
            limitations=("internal_tooling_adoption_not_external_reputation",),
            raw_counts={"cdp_ai_approval_reviews": ai_n},
            evidence_coverage=0.25 if ai_n else 0.1,
        )
    )
    return metrics


def _pillar_performance_aggregate(metrics: list[MetricResult], pillar_key: str) -> float | None:
    """
    Pillar headline performance: weak pillars only use ``ready_now`` ratios so
    certificate/catalog proxies cannot imply maturity.
    """
    weak = pillar_key in WEAK_PROXY_PILLARS
    parts: list[tuple[float, float]] = []
    for m in metrics:
        if m.score is None:
            continue
        if m.readiness in ("future_module_required", "not_instrumented", "evidence_signal"):
            continue
        if weak:
            if m.readiness != "ready_now":
                continue
            parts.append((float(m.score), 1.0))
        else:
            if m.readiness == "ready_now":
                parts.append((float(m.score), 1.0))
            elif m.readiness == "partial_proxy":
                parts.append((float(m.score), 0.52))
            else:
                continue
    if not parts:
        return None
    return sum(s * w for s, w in parts) / sum(w for _, w in parts)


def _compute_pillar_status(pillar_key: str, metrics: list[MetricResult]) -> str:
    r = {m.readiness for m in metrics}
    has_ready = "ready_now" in r
    has_future = "future_module_required" in r
    has_proxy = "partial_proxy" in r
    has_ni = "not_instrumented" in r

    if r <= {"future_module_required", "not_instrumented"}:
        return "future_required" if has_future else "not_instrumented"

    if has_ready and not (has_future or has_proxy or has_ni):
        return "measured"

    if has_ready and (has_future or has_proxy or has_ni):
        return "partial"

    if pillar_key in WEAK_PROXY_PILLARS:
        return "weakly_instrumented"

    if has_proxy:
        return "weakly_instrumented"

    if has_future:
        return "future_required"

    return "partial"


def _pillar_from_metrics(
    pdef: registry.PillarDefinition,
    metrics: list[MetricResult],
    extra_limitations: tuple[str, ...] = (),
    *,
    omit_no_term_window_limitation: bool = False,
) -> PillarResult:
    pillar_score = _pillar_performance_aggregate(metrics, pdef.key)
    cov = coverage_mean([m.evidence_coverage for m in metrics])
    conf = confidence_minimum([m.confidence for m in metrics])
    lims = list(extra_limitations)
    for m in metrics:
        lims.extend(m.limitations)

    rset = {m.readiness for m in metrics}
    if pdef.key in WEAK_PROXY_PILLARS and "ready_now" not in rset:
        cov = min(cov, 0.38)
        lims.append("weak_pillar_no_ready_now_metrics_certificate_or_catalog_proxies_only")

    if any(m.readiness == "future_module_required" for m in metrics):
        lims.append("pillar_includes_future_module_required_metrics_no_performance_credit")

    if pdef.key in WEAK_PROXY_PILLARS and any(
        "certificates." in (m.source or "") for m in metrics
    ):
        lims.append("certificate_rows_used_as_proxy_not_primary_domain_evidence")

    if not omit_no_term_window_limitation:
        lims.append("observatory_no_term_semester_window_applied_to_metrics_v1")

    if (
        pdef.key in WEAK_PROXY_PILLARS
        and pillar_score is None
        and any(m.readiness == "partial_proxy" and m.score is not None for m in metrics)
    ):
        lims.append("proxy_ratio_scores_excluded_from_weak_pillar_headline_performance")

    status = _compute_pillar_status(pdef.key, metrics)

    return PillarResult(
        key=pdef.key,
        label=pdef.label,
        score=pillar_score,
        evidence_coverage=cov,
        confidence=conf,
        metrics=metrics,
        limitations=tuple(sorted(set(lims)))[:28],
        status=status,
    )


def build_observatory_snapshot(
    scope: LeadershipCourseScope,
    *,
    filter_context: ObservatoryFilterContext | None = None,
) -> ObservatorySnapshot:
    """
    Build a read-only structured snapshot for the given leadership course scope.

    Optional ``filter_context`` (Phase 4D) applies preview term/scope cohort for the
    Filter Validation Lab only. When omitted, behaviour matches the pre-4D engine.

    No writes, no audit rows, no Celery/AI. Uses ORM read queries only.
    """
    warnings = list(scope.warnings)
    if filter_context is not None:
        warnings.extend(filter_context.warnings)
        warnings.extend(filter_context.term_context.warnings)

    missing: list[str] = []

    courses_qs = _courses_for_scope(scope)
    if filter_context is not None and scope.scope_type == LeadershipScopeType.GLOBAL:
        from apps.catalog.models import Course

        if filter_context.course_ids:
            courses_qs = Course.objects.filter(active=True, pk__in=filter_context.course_ids).order_by(
                "code",
            )
        else:
            courses_qs = Course.objects.none()

    codes, ids = _course_codes_ids(courses_qs)
    if not codes:
        if scope.scope_type == LeadershipScopeType.GLOBAL:
            missing.append("no_active_courses_in_catalog")
        elif scope.scope_type == LeadershipScopeType.NONE:
            missing.append("leadership_scope_type_none_no_course_cohort")
        else:
            missing.append("no_active_courses_match_scope")

    certs_qs = _certificates_for_scope(scope)
    if (
        filter_context is not None
        and filter_context.term_context
        and not filter_context.term_context.is_all_time
        and _term_strict(filter_context.term_context)
    ):
        certs_qs, cert_warns = _apply_term_to_certificate_qs(certs_qs, filter_context.term_context)
        warnings.extend(cert_warns)

    if (
        scope.scope_type
        in (
            LeadershipScopeType.BRANCH,
            LeadershipScopeType.SPECIALIZATION,
        )
        and certs_qs.count() == 0
    ):
        warnings.append("certificates_excluded_for_branch_specialization_scope_pending_snapshot_rules")
        warnings.append("observatory_branch_specialization_certificate_scope_not_supported_v1")

    if filter_context is None:
        warnings.append("observatory_snapshot_no_term_semester_window_v1")
    else:
        warnings.append("observatory_filtered_measurement_preview_v1")
        if filter_context.term_context.is_all_time:
            warnings.append("observatory_snapshot_no_term_semester_window_v1")
        else:
            warnings.append("observatory_filtered_measurement_preview_term_context_active_v1")

    warnings.append(
        "observatory_certificate_or_catalog_proxies_used_for_research_industry_innovation_not_mature_measurement"
    )

    omit_no_term_lim = bool(
        filter_context is not None and not filter_context.term_context.is_all_time
    )

    tl_metrics = _compute_teaching_learning(codes, ids, scope, fc=filter_context)
    rs_metrics = _compute_research(certs_qs)
    ie_metrics = _compute_industry(courses_qs, certs_qs)
    in_metrics = _compute_innovation(certs_qs)
    rec_metrics = _compute_recognition(certs_qs, codes, fc=filter_context)

    pillars_out: list[PillarResult] = []
    for pdef in registry.PILLARS:
        if pdef.key == "teaching_learning":
            pillars_out.append(
                _pillar_from_metrics(
                    pdef,
                    tl_metrics,
                    omit_no_term_window_limitation=omit_no_term_lim,
                )
            )
        elif pdef.key == "research_knowledge":
            pillars_out.append(
                _pillar_from_metrics(
                    pdef,
                    rs_metrics,
                    omit_no_term_window_limitation=omit_no_term_lim,
                )
            )
        elif pdef.key == "industry_employability":
            pillars_out.append(
                _pillar_from_metrics(
                    pdef,
                    ie_metrics,
                    omit_no_term_window_limitation=omit_no_term_lim,
                )
            )
        elif pdef.key == "innovation_entrepreneurship":
            pillars_out.append(
                _pillar_from_metrics(
                    pdef,
                    in_metrics,
                    omit_no_term_window_limitation=omit_no_term_lim,
                )
            )
        elif pdef.key == "recognition_visibility":
            pillars_out.append(
                _pillar_from_metrics(
                    pdef,
                    rec_metrics,
                    omit_no_term_window_limitation=omit_no_term_lim,
                )
            )

    if len(pillars_out) != 5:
        raise RuntimeError("Observatory snapshot must include exactly five pillars")

    overall_cov = coverage_mean([p.evidence_coverage for p in pillars_out])
    overall = calibrated_overall_performance(pillars_out)
    overall_conf = calibrated_overall_confidence(pillars_out, overall_cov)

    gen_at = datetime.now(timezone.utc).isoformat()
    fc_blob = (
        observatory_filter_context_for_measurement_snapshot(filter_context)
        if filter_context is not None
        else None
    )
    return ObservatorySnapshot(
        snapshot_version=SNAPSHOT_VERSION,
        scope_label=scope.display_label,
        scope_type=str(scope.scope_type),
        generated_at=gen_at,
        overall_score=overall,
        overall_evidence_coverage=overall_cov,
        overall_confidence=overall_conf,
        pillars=pillars_out,
        warnings=tuple(dict.fromkeys(warnings)),
        missing_data=tuple(missing),
        filter_context=fc_blob,
    )
