"""
Read-only CDP AI Review v3 evidence extraction for The Observatory (Phase AI-6B).

No OpenAI calls. No staff-identifying fields. Aggregate signals only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.db.models import QuerySet

from apps.cdp_builder.ai_review_v2_schema import APPROVER_CHECKLIST_KEYS, CREATOR_CHECKLIST_KEYS
from apps.cdp_builder.models import CDPAIReviewJob, CDPDocument

BUNDLE_SCHEMA_VERSION = "cdp_ai_review_v3_bundle"

# CDPs that have typically entered PC / sign-off workflow (approval-eligible proxy).
APPROVAL_ELIGIBLE_CDP_STATUSES = frozenset({"SUBMITTED", "IN_SIGNOFF", "APPROVED", "REJECTED"})

CDP_AI_BASE_LIMITATIONS: tuple[str, ...] = (
    "cdp_ai_v3_all_time_no_term_filter",
    "cdp_ai_v3_advisory_not_final_judgment",
    "cdp_ai_v3_latest_completed_job_per_cdp",
    "cdp_ai_v3_metric_not_staff_punitive",
)

APPROVER_DENOM_LIMITATION = "cdp_ai_v3_approver_denominator_approval_eligible_statuses"


def is_v3_bundle(output_json: Any) -> bool:
    return isinstance(output_json, dict) and output_json.get("schema_version") == BUNDLE_SCHEMA_VERSION


def _checklist_non_pass(checklist: dict[str, Any], keys: tuple[str, ...]) -> bool:
    if not isinstance(checklist, dict):
        return False
    for key in keys:
        val = str(checklist.get(key, "") or "").strip().lower()
        if val and val != "pass":
            return True
    return False


def _clo_ga_non_pass_creator(checklist: dict[str, Any]) -> bool:
    return _checklist_non_pass(checklist, ("clo_coverage_clarity", "ga_mapping_realism"))


def _clo_ga_non_pass_approver(checklist: dict[str, Any]) -> bool:
    return _checklist_non_pass(checklist, ("clo_coverage_sufficiency", "ga_realism"))


def _stage_row_problems(stage: dict[str, Any] | None) -> bool:
    if not isinstance(stage, dict):
        return False
    for row in stage.get("row_reviews") or []:
        if not isinstance(row, dict):
            continue
        verdict = str(row.get("row_verdict") or "").strip().lower()
        if verdict and verdict != "acceptable":
            return True
    pri = stage.get("theory_priority_rows") or stage.get("practical_priority_rows") or []
    if isinstance(pri, list) and len(pri) > 0:
        return True
    return False


def _practical_gap(synthesis: dict[str, Any], stages: dict[str, Any]) -> bool:
    checklist = synthesis.get("checklist") if isinstance(synthesis.get("checklist"), dict) else {}
    if _checklist_non_pass(checklist, ("practical_weekly_plan_coherence",)):
        return True
    return _stage_row_problems(stages.get("practical_evidence") if isinstance(stages, dict) else None)


def _assessment_gap(synthesis: dict[str, Any], stages: dict[str, Any]) -> bool:
    checklist = synthesis.get("checklist") if isinstance(synthesis.get("checklist"), dict) else {}
    if _checklist_non_pass(
        checklist,
        ("methods_activities_assessment_alignment", "assessment_plan_consistency"),
    ):
        return True
    assess = stages.get("assessment_alignment") if isinstance(stages, dict) else None
    if isinstance(assess, dict):
        if assess.get("weekly_assessment_gaps") or assess.get("assessment_priority_actions"):
            gaps = assess.get("weekly_assessment_gaps") or []
            actions = assess.get("assessment_priority_actions") or []
            if (isinstance(gaps, list) and len(gaps) > 0) or (
                isinstance(actions, list) and len(actions) > 0
            ):
                return True
    return False


def _resource_gap(synthesis: dict[str, Any], stages: dict[str, Any]) -> bool:
    checklist = synthesis.get("checklist") if isinstance(synthesis.get("checklist"), dict) else {}
    if _checklist_non_pass(checklist, ("reference_resource_suitability",)):
        return True
    res = stages.get("resource_suitability") if isinstance(stages, dict) else None
    if isinstance(res, dict):
        fit = str(res.get("resource_fit") or "").strip().lower()
        if fit in ("weak", "missing"):
            return True
    return False


def _extract_synthesis(bundle: dict[str, Any]) -> dict[str, Any] | None:
    stages = bundle.get("stages")
    if not isinstance(stages, dict):
        return None
    syn = stages.get("synthesis")
    return syn if isinstance(syn, dict) else None


@dataclass(frozen=True)
class CDPAIEvidenceRecord:
    """Per-CDP aggregate evidence from latest completed v3 jobs (no staff fields)."""

    cdp_document_id: int
    course_code: str
    cdp_status: str
    has_creator_v3: bool = False
    has_approver_v3: bool = False
    improvement_priority: str = ""
    creator_high_priority: bool = False
    creator_priority_weekly_rows: int = 0
    creator_improvement_findings: int = 0
    creator_important_findings: int = 0
    creator_clo_ga_nonpass: bool = False
    creator_practical_gap: bool = False
    creator_assessment_gap: bool = False
    creator_resource_gap: bool = False
    creator_checklist_all_pass: bool = False
    approval_recommendation: str = ""
    approval_risk_level: str = ""
    approver_high_risk: bool = False
    approver_return_recommended: bool = False
    approver_critical_findings: int = 0
    approver_important_findings: int = 0
    approver_enhancement_findings: int = 0
    approver_priority_rows: int = 0
    approver_pc_actions: int = 0
    approver_has_return_remarks: bool = False
    approver_clo_ga_nonpass: bool = False
    approver_practical_gap: bool = False
    approver_assessment_gap: bool = False
    approver_resource_gap: bool = False
    approver_no_critical: bool = True
    weekly_row_problem: bool = False


@dataclass
class CDPAIEvidenceSummary:
    """Cohort-level counts for Observatory metrics."""

    denominator_total: int = 0
    denominator_approval_eligible: int = 0
    creator_coverage: int = 0
    approver_coverage: int = 0
    any_coverage: int = 0
    both_coverage: int = 0
    no_review: int = 0
    high_creator_priority: int = 0
    approver_high_risk: int = 0
    return_recommended: int = 0
    critical_findings: int = 0
    priority_weekly_rows: int = 0
    clo_ga_nonpass: int = 0
    practical_gap: int = 0
    assessment_gap: int = 0
    resource_gap: int = 0
    records: list[CDPAIEvidenceRecord] = field(default_factory=list)


def latest_completed_v3_jobs_for_documents(
    document_ids: list[int],
) -> dict[tuple[int, str], CDPAIReviewJob]:
    """Latest COMPLETED v3 bundle job per (cdp_document_id, purpose)."""
    if not document_ids:
        return {}
    jobs = (
        CDPAIReviewJob.objects.filter(
            cdp_document_id__in=document_ids,
            status=CDPAIReviewJob.Status.COMPLETED,
        )
        .order_by("cdp_document_id", "purpose", "-completed_at", "-pk")
    )
    latest: dict[tuple[int, str], CDPAIReviewJob] = {}
    for job in jobs:
        if not is_v3_bundle(job.output_json):
            continue
        key = (job.cdp_document_id, job.purpose)
        if key not in latest:
            latest[key] = job
    return latest


def evidence_record_from_job(
    *,
    doc: CDPDocument,
    creator_job: CDPAIReviewJob | None,
    approver_job: CDPAIReviewJob | None,
) -> CDPAIEvidenceRecord:
    rec = CDPAIEvidenceRecord(
        cdp_document_id=doc.pk,
        course_code=str(doc.course_code or ""),
        cdp_status=str(doc.status or ""),
    )
    if creator_job and is_v3_bundle(creator_job.output_json):
        rec = _merge_creator(rec, creator_job.output_json)
    if approver_job and is_v3_bundle(approver_job.output_json):
        rec = _merge_approver(rec, approver_job.output_json)
    return rec


def _merge_creator(rec: CDPAIEvidenceRecord, output_json: dict[str, Any]) -> CDPAIEvidenceRecord:
    bundle = output_json
    syn = _extract_synthesis(bundle) or {}
    stages = bundle.get("stages") if isinstance(bundle.get("stages"), dict) else {}
    checklist = syn.get("checklist") if isinstance(syn.get("checklist"), dict) else {}
    ip = str(syn.get("improvement_priority") or "").strip().lower()
    pwr = syn.get("priority_weekly_rows") or []
    findings = syn.get("improvement_findings") or []
    imp_count = sum(
        1
        for f in findings
        if isinstance(f, dict) and str(f.get("severity") or "").strip().lower() == "important"
    )
    all_pass = isinstance(checklist, dict) and all(
        str(checklist.get(k, "") or "").strip().lower() == "pass" for k in CREATOR_CHECKLIST_KEYS
    )
    weekly_problem = _stage_row_problems(stages.get("theory_evidence")) or _stage_row_problems(
        stages.get("practical_evidence")
    )
    return CDPAIEvidenceRecord(
        cdp_document_id=rec.cdp_document_id,
        course_code=rec.course_code,
        cdp_status=rec.cdp_status,
        has_creator_v3=True,
        has_approver_v3=rec.has_approver_v3,
        improvement_priority=ip,
        creator_high_priority=ip == "high",
        creator_priority_weekly_rows=len(pwr) if isinstance(pwr, list) else 0,
        creator_improvement_findings=len(findings) if isinstance(findings, list) else 0,
        creator_important_findings=imp_count,
        creator_clo_ga_nonpass=_clo_ga_non_pass_creator(checklist),
        creator_practical_gap=_practical_gap(syn, stages),
        creator_assessment_gap=_assessment_gap(syn, stages),
        creator_resource_gap=_resource_gap(syn, stages),
        creator_checklist_all_pass=all_pass,
        approval_recommendation=rec.approval_recommendation,
        approval_risk_level=rec.approval_risk_level,
        approver_high_risk=rec.approver_high_risk,
        approver_return_recommended=rec.approver_return_recommended,
        approver_critical_findings=rec.approver_critical_findings,
        approver_important_findings=rec.approver_important_findings,
        approver_enhancement_findings=rec.approver_enhancement_findings,
        approver_priority_rows=rec.approver_priority_rows,
        approver_pc_actions=rec.approver_pc_actions,
        approver_has_return_remarks=rec.approver_has_return_remarks,
        approver_clo_ga_nonpass=rec.approver_clo_ga_nonpass,
        approver_practical_gap=rec.approver_practical_gap,
        approver_assessment_gap=rec.approver_assessment_gap,
        approver_resource_gap=rec.approver_resource_gap,
        approver_no_critical=rec.approver_no_critical,
        weekly_row_problem=weekly_problem or rec.weekly_row_problem,
    )


def _merge_approver(rec: CDPAIEvidenceRecord, output_json: dict[str, Any]) -> CDPAIEvidenceRecord:
    bundle = output_json
    syn = _extract_synthesis(bundle) or {}
    stages = bundle.get("stages") if isinstance(bundle.get("stages"), dict) else {}
    checklist = syn.get("checklist") if isinstance(syn.get("checklist"), dict) else {}
    rec_val = str(syn.get("approval_recommendation") or "").strip().upper()
    risk = str(syn.get("approval_risk_level") or "").strip().lower()
    critical = syn.get("critical_findings") or []
    important = syn.get("important_findings") or []
    enhancement = syn.get("enhancement_findings") or []
    prows = syn.get("priority_rows_for_pc_attention") or []
    actions = syn.get("pc_enforceable_actions") or []
    remarks = str(syn.get("suggested_return_remarks") or "").strip()
    crit_n = len(critical) if isinstance(critical, list) else 0
    weekly_problem = rec.weekly_row_problem or _stage_row_problems(
        stages.get("theory_evidence")
    ) or _stage_row_problems(stages.get("practical_evidence"))
    return CDPAIEvidenceRecord(
        cdp_document_id=rec.cdp_document_id,
        course_code=rec.course_code,
        cdp_status=rec.cdp_status,
        has_creator_v3=rec.has_creator_v3,
        has_approver_v3=True,
        improvement_priority=rec.improvement_priority,
        creator_high_priority=rec.creator_high_priority,
        creator_priority_weekly_rows=rec.creator_priority_weekly_rows,
        creator_improvement_findings=rec.creator_improvement_findings,
        creator_important_findings=rec.creator_important_findings,
        creator_clo_ga_nonpass=rec.creator_clo_ga_nonpass,
        creator_practical_gap=rec.creator_practical_gap,
        creator_assessment_gap=rec.creator_assessment_gap,
        creator_resource_gap=rec.creator_resource_gap,
        creator_checklist_all_pass=rec.creator_checklist_all_pass,
        approval_recommendation=rec_val,
        approval_risk_level=risk,
        approver_high_risk=risk == "high",
        approver_return_recommended=rec_val == "RETURN_FOR_REVISION",
        approver_critical_findings=crit_n,
        approver_important_findings=len(important) if isinstance(important, list) else 0,
        approver_enhancement_findings=len(enhancement) if isinstance(enhancement, list) else 0,
        approver_priority_rows=len(prows) if isinstance(prows, list) else 0,
        approver_pc_actions=len(actions) if isinstance(actions, list) else 0,
        approver_has_return_remarks=bool(remarks),
        approver_clo_ga_nonpass=_clo_ga_non_pass_approver(checklist),
        approver_practical_gap=_practical_gap(syn, stages) or rec.creator_practical_gap,
        approver_assessment_gap=_assessment_gap(syn, stages) or rec.creator_assessment_gap,
        approver_resource_gap=_resource_gap(syn, stages) or rec.creator_resource_gap,
        approver_no_critical=crit_n == 0,
        weekly_row_problem=weekly_problem,
    )


def build_evidence_summary(cdp_qs: QuerySet[CDPDocument]) -> CDPAIEvidenceSummary:
    """Build aggregate evidence for scoped CDP documents (all-time)."""
    docs = list(cdp_qs.only("pk", "course_code", "status"))
    summary = CDPAIEvidenceSummary(denominator_total=len(docs))
    if not docs:
        return summary

    doc_ids = [d.pk for d in docs]
    latest = latest_completed_v3_jobs_for_documents(doc_ids)

    for doc in docs:
        creator_job = latest.get((doc.pk, CDPAIReviewJob.Purpose.OWNER_REVIEW))
        approver_job = latest.get((doc.pk, CDPAIReviewJob.Purpose.APPROVAL_REVIEW))
        rec = evidence_record_from_job(doc=doc, creator_job=creator_job, approver_job=approver_job)
        summary.records.append(rec)

        if doc.status in APPROVAL_ELIGIBLE_CDP_STATUSES:
            summary.denominator_approval_eligible += 1

        if rec.has_creator_v3:
            summary.creator_coverage += 1
        if rec.has_approver_v3:
            summary.approver_coverage += 1
        if rec.has_creator_v3 or rec.has_approver_v3:
            summary.any_coverage += 1
        if rec.has_creator_v3 and rec.has_approver_v3:
            summary.both_coverage += 1
        if not rec.has_creator_v3 and not rec.has_approver_v3:
            summary.no_review += 1

        if rec.creator_high_priority:
            summary.high_creator_priority += 1
        if rec.approver_high_risk:
            summary.approver_high_risk += 1
        if rec.approver_return_recommended:
            summary.return_recommended += 1
        if rec.approver_critical_findings > 0:
            summary.critical_findings += 1
        if rec.creator_priority_weekly_rows > 0 or rec.approver_priority_rows > 0:
            summary.priority_weekly_rows += 1
        if rec.creator_clo_ga_nonpass or rec.approver_clo_ga_nonpass:
            summary.clo_ga_nonpass += 1
        if rec.creator_practical_gap or rec.approver_practical_gap:
            summary.practical_gap += 1
        if rec.creator_assessment_gap or rec.approver_assessment_gap:
            summary.assessment_gap += 1
        if rec.creator_resource_gap or rec.approver_resource_gap:
            summary.resource_gap += 1

    return summary


def records_for_course_codes(course_codes: set[str] | frozenset[str]) -> list[CDPAIEvidenceRecord]:
    """Convenience: scoped records by course_code (all matching CDP rows)."""
    if not course_codes:
        return []
    qs = CDPDocument.objects.filter(course_code__in=course_codes)
    return build_evidence_summary(qs).records
