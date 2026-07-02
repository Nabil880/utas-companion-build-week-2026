"""Internal creator AI context for Program Coordinator approval synthesis (Phase 6C)."""

from __future__ import annotations

from typing import Any

from apps.cdp_builder.ai_baseline import get_cdp_ai_baseline
from apps.cdp_builder.ai_jobs import (
    OWNER_AI_REVIEW_PURPOSES,
    latest_completed_creator_ai_job_for_document,
)
from apps.cdp_builder.cdp_practical_lab import cdp_requires_practical_lab_component
from apps.cdp_builder.models import CDPAIReviewJob, CDPDocument

_PRACTICAL_AREAS = frozenset({"practical_weekly_plan"})


def _compact_creator_v3_synthesis(
    bundle: dict[str, Any],
    *,
    practical_applicable: bool,
) -> dict[str, Any]:
    synthesis = (bundle.get("stages") or {}).get("synthesis") or {}
    findings: list[dict[str, str]] = []
    for row in synthesis.get("improvement_findings") or []:
        if not isinstance(row, dict):
            continue
        area = str(row.get("area") or "").strip()
        if not practical_applicable and area in _PRACTICAL_AREAS:
            continue
        findings.append(
            {
                "area": area,
                "issue": str(row.get("issue") or "").strip(),
                "suggested_fix": str(row.get("suggested_fix") or "").strip(),
            }
        )
        if len(findings) >= 6:
            break
    priority_rows: list[dict[str, str]] = []
    for row in synthesis.get("priority_weekly_rows") or []:
        if not isinstance(row, dict):
            continue
        section = str(row.get("section") or "").strip()
        if not practical_applicable and section == "practical":
            continue
        priority_rows.append(
            {
                "section": section,
                "week_no": str(row.get("week_no") or "").strip(),
                "topic": str(row.get("topic") or "").strip(),
                "problem": str(row.get("problem") or "").strip(),
            }
        )
        if len(priority_rows) >= 5:
            break
    return {
        "quick_summary": str(synthesis.get("quick_summary") or "").strip(),
        "main_problem": str(synthesis.get("main_problem") or "").strip(),
        "improvement_findings": findings,
        "priority_weekly_rows": priority_rows,
        "next_steps": [
            str(x).strip()
            for x in (synthesis.get("next_steps_for_creator") or [])[:5]
            if str(x).strip()
        ],
    }


def _compact_followup_review(
    bundle: dict[str, Any],
    *,
    practical_applicable: bool,
) -> dict[str, Any]:
    review = bundle.get("followup_review") if isinstance(bundle.get("followup_review"), dict) else {}
    if not review and isinstance(bundle.get("stages"), dict):
        review = bundle["stages"].get("followup") or {}
    addressed: list[dict[str, str]] = []
    for row in review.get("suggestions_addressed") or []:
        if not isinstance(row, dict):
            continue
        area = str(row.get("area") or "").strip()
        if not practical_applicable and area in _PRACTICAL_AREAS:
            continue
        addressed.append(
            {
                "area": area,
                "status": str(row.get("status") or "").strip(),
                "original_issue": str(row.get("original_issue") or "").strip(),
                "evidence": str(row.get("evidence") or "").strip(),
            }
        )
        if len(addressed) >= 8:
            break
    remaining: list[dict[str, str]] = []
    for row in review.get("remaining_suggestions") or []:
        if not isinstance(row, dict):
            continue
        area = str(row.get("area") or "").strip()
        if not practical_applicable and area in _PRACTICAL_AREAS:
            continue
        remaining.append(
            {
                "area": area,
                "issue": str(row.get("issue") or "").strip(),
                "suggested_fix": str(row.get("suggested_fix") or "").strip(),
            }
        )
        if len(remaining) >= 6:
            break
    out: dict[str, Any] = {
        "review_summary": str(review.get("review_summary") or "").strip(),
        "suggestions_addressed": addressed,
        "remaining_suggestions": remaining,
        "strengths": [
            str(x).strip() for x in (review.get("strengths") or [])[:4] if str(x).strip()
        ],
    }
    if "improvement_percent" in bundle:
        try:
            out["improvement_percent"] = int(bundle["improvement_percent"])
        except (TypeError, ValueError):
            pass
    elif "improvement_percent" in review:
        try:
            out["improvement_percent"] = int(review["improvement_percent"])
        except (TypeError, ValueError):
            pass
    return out


def build_approval_creator_context(doc: CDPDocument) -> dict[str, Any] | None:
    """
    Compact internal creator AI context for approver synthesis (prompt-only).

    Returns None when no baseline or completed creator AI results exist.
    """
    practical_applicable = cdp_requires_practical_lab_component(doc)
    baseline = get_cdp_ai_baseline(doc)
    latest_job = latest_completed_creator_ai_job_for_document(doc)

    if not baseline and not latest_job:
        return None

    ctx: dict[str, Any] = {
        "course_type_has_no_practical_component": not practical_applicable,
    }

    if baseline and isinstance(baseline.baseline_output_json, dict):
        compact = _compact_creator_v3_synthesis(
            baseline.baseline_output_json,
            practical_applicable=practical_applicable,
        )
        if any(
            [
                compact.get("quick_summary"),
                compact.get("main_problem"),
                compact.get("improvement_findings"),
            ]
        ):
            ctx["first_creator_review"] = compact

    if latest_job:
        output_json = latest_job.output_json if isinstance(latest_job.output_json, dict) else {}
        if latest_job.purpose == CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW:
            compact = _compact_followup_review(output_json, practical_applicable=practical_applicable)
            if any(
                [
                    compact.get("review_summary"),
                    compact.get("suggestions_addressed"),
                    compact.get("remaining_suggestions"),
                ]
            ):
                ctx["latest_creator_review"] = compact
        else:
            compact = _compact_creator_v3_synthesis(output_json, practical_applicable=practical_applicable)
            if any(
                [
                    compact.get("quick_summary"),
                    compact.get("main_problem"),
                    compact.get("improvement_findings"),
                ]
            ):
                ctx["latest_creator_review"] = compact

    if not ctx.get("first_creator_review") and not ctx.get("latest_creator_review"):
        return None
    return ctx
