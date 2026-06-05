"""
Read-only Course Audit AI evidence extraction for The Observatory (Phase AI-8A).

No OpenAI calls. No raw handout text, pipeline outputs, or admin diagnostics.
One aggregate record per CourseAuditRequest (not per AI job).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.db.models import QuerySet

from apps.course_audit.models import CourseAuditRequest
from apps.course_audit.result_normalization import normalize_course_audit_result
from apps.course_audit.services import effective_audit_result_json

COURSE_AUDIT_AI_BASE_LIMITATIONS: tuple[str, ...] = (
    "course_audit_ai_evidence_signal_not_scored",
    "course_audit_ai_all_time_no_term_filter",
    "course_audit_ai_counts_completed_ai_audits_only",
    "course_audit_deleted_audits_excluded",
)

COMPLETED_AI_AUDIT_STATUSES: frozenset[str] = frozenset(
    {
        "AI_AUDITED",
        "OWNER_SIGNED",
        "SENT_TO_PC",
        "PC_SIGNED",
        "SENT_TO_CC",
        "COMPLETED",
    }
)

PC_CRITERION_COVERAGE = "coverage_vs_outcomes"
PC_CRITERION_INNOVATION = "innovative_methods"
PC_CRITERION_SEQUENCE = "logical_sequence"

CC_CRITERION_TEMPLATE = "template_utilized"
CC_CRITERION_OUTCOMES = "outcomes_per_chapter"
CC_CRITERION_CAPTIONS = "captions_present"
CC_CRITERION_ORGANIZATION = "organization"
CC_CRITERION_LINGUISTIC = "linguistic_clarity"
CC_CRITERION_CITATION = "proper_citation"
CC_CRITERION_REFERENCES = "relevant_references"


def _norm(value: Any) -> str:
    return str(value or "").strip().lower()


def _pc_rating_map(result: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for row in result.get("pc_review") or []:
        if not isinstance(row, dict):
            continue
        crit = str(row.get("criterion") or "").strip()
        if crit:
            out[crit] = _norm(row.get("rating"))
    return out


def _cc_answer_map(result: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for row in result.get("cc_review") or []:
        if not isinstance(row, dict):
            continue
        crit = str(row.get("criterion") or "").strip()
        if crit:
            out[crit] = _norm(row.get("yes_no"))
    return out


def _pc_below(ratings: dict[str, str], criterion: str) -> bool:
    return ratings.get(criterion) == "below"


def _cc_gap(answers: dict[str, str], criterion: str) -> bool:
    val = answers.get(criterion, "")
    return val in {"no", "partial"}


def has_completed_ai_audit(req: CourseAuditRequest) -> bool:
    if req.is_deleted:
        return False
    if (req.status or "").strip() not in COMPLETED_AI_AUDIT_STATUSES:
        return False
    if not req.audit_result_json:
        return False
    normalized = normalize_course_audit_result(req.audit_result_json)
    if (normalized.get("overall_summary") or "").strip():
        return True
    if normalized.get("pc_review") or normalized.get("cc_review"):
        return True
    return False


@dataclass(frozen=True)
class CourseAuditAIEvidenceRecord:
    """Per-request aggregate evidence (no staff or file content)."""

    course_audit_request_id: int
    course_id: int
    course_code: str
    status: str
    pc_coverage_below: bool = False
    pc_innovation_below: bool = False
    pc_sequence_below: bool = False
    cc_template_gap: bool = False
    cc_outcomes_gap: bool = False
    cc_caption_gap: bool = False
    cc_organization_gap: bool = False
    cc_linguistic_gap: bool = False
    cc_references_gap: bool = False
    any_major_gap: bool = False


@dataclass
class CourseAuditAIEvidenceSummary:
    """Cohort-level counts for Observatory metrics."""

    denominator_courses: int = 0
    courses_with_ai_audit: int = 0
    ai_audited_requests: int = 0
    pc_coverage_below: int = 0
    pc_innovation_below: int = 0
    pc_sequence_below: int = 0
    cc_template_gap: int = 0
    cc_outcomes_gap: int = 0
    cc_caption_gap: int = 0
    cc_organization_gap: int = 0
    cc_linguistic_gap: int = 0
    cc_references_gap: int = 0
    any_major_gap: int = 0
    records: list[CourseAuditAIEvidenceRecord] = field(default_factory=list)


def evidence_record_from_request(req: CourseAuditRequest) -> CourseAuditAIEvidenceRecord | None:
    if not has_completed_ai_audit(req):
        return None
    effective = effective_audit_result_json(req)
    pc = _pc_rating_map(effective)
    cc = _cc_answer_map(effective)

    pc_cov = _pc_below(pc, PC_CRITERION_COVERAGE)
    pc_inn = _pc_below(pc, PC_CRITERION_INNOVATION)
    pc_seq = _pc_below(pc, PC_CRITERION_SEQUENCE)
    cc_tpl = _cc_gap(cc, CC_CRITERION_TEMPLATE)
    cc_out = _cc_gap(cc, CC_CRITERION_OUTCOMES)
    cc_cap = _cc_gap(cc, CC_CRITERION_CAPTIONS)
    cc_org = _cc_gap(cc, CC_CRITERION_ORGANIZATION)
    cc_lin = _cc_gap(cc, CC_CRITERION_LINGUISTIC)
    cc_ref = _cc_gap(cc, CC_CRITERION_CITATION) or _cc_gap(cc, CC_CRITERION_REFERENCES)

    any_gap = any((pc_cov, pc_inn, pc_seq, cc_tpl, cc_out, cc_cap, cc_org, cc_lin, cc_ref))

    course = req.course
    return CourseAuditAIEvidenceRecord(
        course_audit_request_id=req.pk,
        course_id=req.course_id,
        course_code=str(getattr(course, "code", "") or ""),
        status=str(req.status or ""),
        pc_coverage_below=pc_cov,
        pc_innovation_below=pc_inn,
        pc_sequence_below=pc_seq,
        cc_template_gap=cc_tpl,
        cc_outcomes_gap=cc_out,
        cc_caption_gap=cc_cap,
        cc_organization_gap=cc_org,
        cc_linguistic_gap=cc_lin,
        cc_references_gap=cc_ref,
        any_major_gap=any_gap,
    )


def build_evidence_summary(
    audit_qs: QuerySet[CourseAuditRequest],
    *,
    scoped_course_ids: set[int] | frozenset[int],
    approved_cdp_course_codes: set[str] | frozenset[str],
) -> CourseAuditAIEvidenceSummary:
    """
  Build aggregate evidence for scoped course audits (all-time).

  ``denominator_courses``: scoped courses with an approved CDP or any non-deleted audit request.
  Gap-share denominators use AI-audited requests only.
    """
    from apps.catalog.models import Course

    summary = CourseAuditAIEvidenceSummary()
    if not scoped_course_ids:
        return summary

    active_audits = list(
        audit_qs.filter(is_deleted=False, course_id__in=scoped_course_ids).select_related("course")
    )

    courses_with_audit: set[int] = set()
    courses_with_approved_cdp: set[int] = set()
    if approved_cdp_course_codes:
        courses_with_approved_cdp = set(
            Course.objects.filter(
                pk__in=scoped_course_ids,
                code__in=approved_cdp_course_codes,
                active=True,
            ).values_list("pk", flat=True)
        )

    for req in active_audits:
        courses_with_audit.add(req.course_id)

    denom_courses = courses_with_audit | courses_with_approved_cdp
    summary.denominator_courses = len(denom_courses)

    courses_ai_audited: set[int] = set()
    for req in active_audits:
        rec = evidence_record_from_request(req)
        if rec is None:
            continue
        summary.records.append(rec)
        summary.ai_audited_requests += 1
        courses_ai_audited.add(rec.course_id)

        if rec.pc_coverage_below:
            summary.pc_coverage_below += 1
        if rec.pc_innovation_below:
            summary.pc_innovation_below += 1
        if rec.pc_sequence_below:
            summary.pc_sequence_below += 1
        if rec.cc_template_gap:
            summary.cc_template_gap += 1
        if rec.cc_outcomes_gap:
            summary.cc_outcomes_gap += 1
        if rec.cc_caption_gap:
            summary.cc_caption_gap += 1
        if rec.cc_organization_gap:
            summary.cc_organization_gap += 1
        if rec.cc_linguistic_gap:
            summary.cc_linguistic_gap += 1
        if rec.cc_references_gap:
            summary.cc_references_gap += 1
        if rec.any_major_gap:
            summary.any_major_gap += 1

    summary.courses_with_ai_audit = len(courses_ai_audited)
    return summary
