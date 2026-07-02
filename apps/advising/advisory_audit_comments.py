"""
System-generated auditor comments for Advisory Audit (Phase 2C).
"""

from __future__ import annotations

from .advisory_audit_advisors import is_pt_student_id
from .advisory_audit_checks import build_header_checklist_context
from .advisory_audit_form_evidence import (
    advising_session_missing_for_samples,
    mixing_undertaking_missing_for_sampled_advisees,
    probation_evidence_missing_for_advisor_row,
)
from .advisory_audit_sample_checks import effective_check_display


def _normalized_check_value(check: dict | None) -> str:
    return str((check or {}).get("value") or "").strip().upper()


def build_system_auditor_comments_for_advisor_row(advisor_row) -> str:
    """
    Build concise auditor comments from sample A–G checks and header checklist findings.
    """
    header = build_header_checklist_context(advisor_row)
    samples = list(advisor_row.sample_rows.all())

    issues: list[str] = []

    if header.get("list_no") == "X":
        issues.append("MyAdvisee list is missing or stale")

    if probation_evidence_missing_for_advisor_row(advisor_row):
        issues.append("Probation undertaking evidence missing for probation advisee(s)")

    if advising_session_missing_for_samples(advisor_row):
        issues.append("Advising session records missing for sampled advisee(s)")

    if mixing_undertaking_missing_for_sampled_advisees(advisor_row):
        issues.append(
            "Mixing higher-level courses undertaking missing for selected mixing advisee(s)"
        )

    transcript_issue = False
    timetable_issue = False
    mapping_issue = False
    sps_issue = False

    for sample in samples:
        checks = sample.checks_json or {}
        profile = sample.profile
        a_val = _normalized_check_value(effective_check_display("A", checks.get("A"), profile=profile))
        d_val = _normalized_check_value(effective_check_display("D", checks.get("D"), profile=profile))
        e_val = _normalized_check_value(effective_check_display("E", checks.get("E"), profile=profile))
        f_val = _normalized_check_value(effective_check_display("F", checks.get("F"), profile=profile))

        if a_val in {"REVIEW", "MISSING"}:
            remark = str((checks.get("A") or {}).get("remark") or "").lower()
            if a_val == "REVIEW" and "does not align" in remark:
                transcript_issue = True
            elif a_val == "REVIEW":
                transcript_issue = True
            elif a_val == "MISSING":
                transcript_issue = True

        if d_val == "MISSING":
            timetable_issue = True

        if e_val == "NO":
            sps_issue = True

        if f_val == "NO":
            mapping_issue = True

    if transcript_issue:
        issues.append("Transcript mismatch detected for selected advisee(s)")
    if timetable_issue:
        issues.append("timetable evidence is incomplete")
    if mapping_issue:
        has_pt = any(is_pt_student_id(s.student_id or "") for s in samples)
        if has_pt:
            issues.append("PT mapping form evidence is missing for selected PT advisee(s)")
        else:
            issues.append("Mapping form evidence is missing for selected advisee(s)")
    if sps_issue:
        issues.append("SPS return evidence is incomplete for selected advisee(s)")

    deduped: list[str] = []
    seen: set[str] = set()
    for phrase in issues:
        if phrase not in seen:
            seen.add(phrase)
            deduped.append(phrase)

    if not deduped:
        if advisor_row.sample_size == 0:
            return (
                "No eligible advisees were available to sample; "
                "confirm roster and evidence before sign-off."
            )
        return "No major issues detected in the generated sample."

    return "; ".join(deduped) + "."


def resolve_final_auditor_comments(*, system_text: str, registrar_text: str) -> str:
    """Registrar text wins when non-blank; otherwise use system-generated text."""
    registrar = (registrar_text or "").strip()
    if registrar:
        return registrar
    return (system_text or "").strip()
