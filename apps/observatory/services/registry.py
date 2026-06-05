"""
Internal pillar registry for The Observatory (not for operational module UI).

Five strategic pillars — keys stable for snapshots / future AI consumption.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PillarDefinition:
    key: str
    label: str
    description: str
    metric_keys: tuple[str, ...]


PILLARS: tuple[PillarDefinition, ...] = (
    PillarDefinition(
        key="teaching_learning",
        label="Teaching & Learning Quality",
        description=(
            "Course delivery evidence: CDPs, exam moderation, course audits, "
            "grade analysis workflows, advising analysis readiness, and related operations signals."
        ),
        metric_keys=(
            "tl_cdp_approved_share",
            "tl_exam_moderation_approved_share",
            "tl_course_audit_completed_share",
            "tl_grade_analysis_approved_share",
            "tl_advising_analysis_ready_share",
            "tl_academic_operations_done_share",
            "tl_cdp_ai_v3_creator_review_coverage",
            "tl_cdp_ai_v3_approver_review_coverage",
            "tl_cdp_ai_v3_any_review_coverage",
            "tl_cdp_ai_v3_both_reviews_coverage",
            "tl_cdp_ai_v3_no_review_share",
            "tl_cdp_ai_v3_high_creator_priority_share",
            "tl_cdp_ai_v3_approver_high_risk_share",
            "tl_cdp_ai_v3_return_recommended_share",
            "tl_cdp_ai_v3_critical_findings_share",
            "tl_cdp_ai_v3_priority_weekly_rows_share",
            "tl_cdp_ai_v3_clo_ga_nonpass_share",
            "tl_cdp_ai_v3_practical_evidence_gap_share",
            "tl_cdp_ai_v3_assessment_alignment_gap_share",
            "tl_cdp_ai_v3_resource_suitability_gap_share",
            "tl_course_audit_ai_completed_share",
            "tl_course_audit_ai_pc_coverage_below_share",
            "tl_course_audit_ai_pc_innovation_below_share",
            "tl_course_audit_ai_pc_sequence_below_share",
            "tl_course_audit_ai_cc_template_gap_share",
            "tl_course_audit_ai_cc_outcomes_per_chapter_gap_share",
            "tl_course_audit_ai_cc_caption_gap_share",
            "tl_course_audit_ai_cc_organization_gap_share",
            "tl_course_audit_ai_cc_linguistic_clarity_gap_share",
            "tl_course_audit_ai_cc_references_gap_share",
            "tl_course_audit_ai_any_major_gap_share",
            "tl_advising_profiles_covered_share",
            "tl_advising_ai_completed_share",
            "tl_advising_ai_failed_share",
            "tl_advising_probation_risk_share",
            "tl_advising_progression_warning_share",
            "tl_advising_level_mixing_warning_share",
            "tl_advising_study_duration_warning_share",
            "tl_advising_repeat_failure_risk_share",
            "tl_advising_missing_timetable_share",
            "tl_advising_any_academic_risk_share",
        ),
    ),
    PillarDefinition(
        key="research_knowledge",
        label="Research & Knowledge Production",
        description=(
            "Research outputs and scholarly activity. Companion has no dedicated research portfolio module."
        ),
        metric_keys=(
            "rs_research_index_future",
            "rs_cert_seminar_guest_proxy_count",
        ),
    ),
    PillarDefinition(
        key="industry_employability",
        label="Industry & Employability",
        description=(
            "Industry engagement and employability proxies using certificates and catalog delivery mode only."
        ),
        metric_keys=(
            "ie_industry_visit_cert_count",
            "ie_sponsorship_cert_count",
            "ie_course_delivery_hybrid_online_share",
            "ie_employability_future",
        ),
    ),
    PillarDefinition(
        key="innovation_entrepreneurship",
        label="Innovation & Entrepreneurship",
        description=(
            "Innovation pipelines and competitions; weak proxies from certificate categories until dedicated modules exist."
        ),
        metric_keys=(
            "in_cert_innovation_proxy_count",
            "in_competition_pipeline_future",
        ),
    ),
    PillarDefinition(
        key="recognition_visibility",
        label="Recognition & External Visibility",
        description=(
            "Certificates & recognition workflow completion and external-facing fields; internal tooling adoption proxies."
        ),
        metric_keys=(
            "rec_cert_completed_share",
            "rec_cert_returned_share",
            "rec_cert_external_org_share",
            "rec_cdp_ai_review_count",
        ),
    ),
)


def get_pillar_by_key(key: str) -> PillarDefinition | None:
    for p in PILLARS:
        if p.key == key:
            return p
    return None


def all_pillar_keys() -> tuple[str, ...]:
    return tuple(p.key for p in PILLARS)
