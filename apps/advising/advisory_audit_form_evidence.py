"""
Official Advisory Action evidence for Advisory Audit (W3D).

Consumes advisor- or student-signed official forms as audit evidence without
changing sampling, advisor selection, or stored A–G sample checks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from django.utils import timezone

from apps.advising.advisory_audit_sampling import student_has_mixing_status
from apps.advising.models import AdvisingAction, AdvisingStudentProfile

OFFICIAL_FORM_EVIDENCE_STATUSES = frozenset(
    {
        AdvisingAction.STATUS_ADVISOR_SIGNED,
        AdvisingAction.STATUS_COMPLETED,
    }
)


@dataclass(frozen=True)
class OfficialFormEvidence:
    action: AdvisingAction

    @property
    def student_signed(self) -> bool:
        return self.action.status == AdvisingAction.STATUS_COMPLETED


def _profile_is_probation_advisee(profile: AdvisingStudentProfile) -> bool:
    return bool(profile.is_on_probation or (profile.probation_label or "").strip())


def _parse_audit_term(run) -> tuple[str, str]:
    label = (run.target_term_label or "").strip()
    year_match = re.search(r"(20\d{2})", label)
    academic_year = year_match.group(1) if year_match else ""
    semester = ""
    for token in ("Fall", "Spring", "Summer"):
        if token.lower() in label.lower():
            semester = token
            break
    if not semester and run.target_term_code:
        code = (run.target_term_code or "").strip()
        if code and code.upper() != "ANY":
            for token in ("Fall", "Spring", "Summer"):
                if token.lower() in code.lower():
                    semester = token
                    break
            if not semester:
                semester = code.title()
    return academic_year, semester


def _semester_from_month(month: int) -> str:
    if month in (1, 2, 3, 4, 5, 6):
        return "Spring"
    if month in (7, 8):
        return "Summer"
    return "Fall"


def _semester_tokens_match(audit_semester: str, candidate: str) -> bool:
    audit = (audit_semester or "").strip().lower()
    value = (candidate or "").strip().lower()
    if not audit or not value:
        return True
    return audit in value or value in audit


def _payload_term_decision(payload: dict, audit_year: str, audit_semester: str) -> bool | None:
    ay = str(payload.get("academic_year") or "").strip()
    sem = str(payload.get("semester") or "").strip()
    if ay or sem:
        if audit_year and ay and ay != audit_year:
            return False
        if audit_semester and sem and not _semester_tokens_match(audit_semester, sem):
            return False
        if audit_year and ay == audit_year:
            return True
        if audit_semester and sem and _semester_tokens_match(audit_semester, sem):
            return True
        return None

    for date_key in ("form_date", "advising_date"):
        raw = str(payload.get(date_key) or "").strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
            continue
        dt = datetime.strptime(raw, "%Y-%m-%d").date()
        if audit_year and str(dt.year) != audit_year:
            return False
        if audit_semester:
            derived = _semester_from_month(dt.month)
            if not _semester_tokens_match(audit_semester, derived):
                return False
        return True
    return None


def _signed_at_term_decision(signed_at, audit_year: str, audit_semester: str) -> bool:
    if not signed_at:
        return False
    local = timezone.localtime(signed_at)
    if audit_year and str(local.year) != audit_year:
        return False
    if audit_semester:
        derived = _semester_from_month(local.month)
        if not _semester_tokens_match(audit_semester, derived):
            return False
    return bool(audit_year or audit_semester)


def action_matches_audit_term(action: AdvisingAction, run) -> bool:
    if run is None:
        return True
    audit_year, audit_semester = _parse_audit_term(run)
    if not audit_year and not audit_semester:
        return True

    payload = action.structured_payload_json or {}
    decision = _payload_term_decision(payload, audit_year, audit_semester)
    if decision is True:
        return True
    if decision is False:
        return False

    signed_at = action.student_signed_at or action.advisor_signed_at
    return _signed_at_term_decision(signed_at, audit_year, audit_semester)


def _action_has_advisor_signature(action: AdvisingAction) -> bool:
    return bool(action.advisor_signed_at)


def _best_official_form_evidence(
    profile: AdvisingStudentProfile,
    run,
    *,
    action_type: str,
) -> OfficialFormEvidence | None:
    candidates = (
        AdvisingAction.objects.filter(
            student=profile,
            action_type=action_type,
            status__in=OFFICIAL_FORM_EVIDENCE_STATUSES,
        )
        .order_by("-student_signed_at", "-advisor_signed_at", "-updated_at", "-id")
    )
    best: OfficialFormEvidence | None = None
    for action in candidates:
        if not _action_has_advisor_signature(action):
            continue
        if not action_matches_audit_term(action, run):
            continue
        evidence = OfficialFormEvidence(action=action)
        if evidence.student_signed:
            return evidence
        if best is None:
            best = evidence
    return best


def find_advising_session_evidence(
    profile: AdvisingStudentProfile,
    run,
) -> OfficialFormEvidence | None:
    return _best_official_form_evidence(
        profile,
        run,
        action_type=AdvisingAction.TYPE_FORM_ADVISING_SESSION,
    )


def find_probation_undertaking_evidence(
    profile: AdvisingStudentProfile,
    run,
) -> OfficialFormEvidence | None:
    return _best_official_form_evidence(
        profile,
        run,
        action_type=AdvisingAction.TYPE_FORM_PROBATION_UNDERTAKING,
    )


def find_level_mixing_undertaking_evidence(
    profile: AdvisingStudentProfile,
    run,
) -> OfficialFormEvidence | None:
    return _best_official_form_evidence(
        profile,
        run,
        action_type=AdvisingAction.TYPE_FORM_LEVEL_MIXING_UNDERTAKING,
    )


def profile_has_legacy_probation_maintenance_evidence(profile: AdvisingStudentProfile) -> bool:
    """Legacy undertaking or documented meeting evidence (fallback only)."""
    active = AdvisingAction.objects.filter(student=profile).exclude(
        status=AdvisingAction.STATUS_CANCELLED
    )
    if active.filter(action_type=AdvisingAction.TYPE_UNDERTAKING).exists():
        return True
    meetings = active.filter(action_type=AdvisingAction.TYPE_MEETING)
    if meetings.filter(meeting_date__isnull=False).exists():
        return True
    if meetings.exclude(undertaking_trigger="").exists():
        return True
    if meetings.exclude(concerns_discussed="").exists():
        return True
    if meetings.exclude(agreed_actions="").exists():
        return True
    return False


def profile_has_probation_evidence_for_audit(profile: AdvisingStudentProfile, run) -> bool:
    if find_probation_undertaking_evidence(profile, run):
        return True
    return profile_has_legacy_probation_maintenance_evidence(profile)


def _sample_profile(advisor_row, sample) -> AdvisingStudentProfile | None:
    if sample.profile_id:
        return sample.profile
    return (
        AdvisingStudentProfile.objects.filter(
            advisor_id=advisor_row.advisor_id,
            student_id=sample.student_id,
        )
        .order_by("id")
        .first()
    )


def summarize_advising_session_evidence_for_samples(advisor_row) -> str:
    run = advisor_row.run
    samples = list(advisor_row.sample_rows.all())
    if not samples:
        return "Advising session records missing or not found for sampled advisee(s)."

    found_count = 0
    completed_count = 0
    resolvable = 0

    for sample in samples:
        profile = _sample_profile(advisor_row, sample)
        if not profile:
            continue
        resolvable += 1
        evidence = find_advising_session_evidence(profile, run)
        if not evidence:
            continue
        found_count += 1
        if evidence.student_signed:
            completed_count += 1

    if found_count == 0:
        return "Advising session records missing or not found for sampled advisee(s)."
    if resolvable and found_count < resolvable:
        return (
            "Advising session records found for some sampled advisee(s); "
            "records missing for others."
        )
    if completed_count > 0:
        return "Student-signed advising session found for sampled advisee(s)."
    return "Advisor-signed advising session found for sampled advisee(s)."


def probation_evidence_summary_for_advisor_row(advisor_row) -> dict[str, str | int | bool]:
    run = advisor_row.run
    advisor_id = advisor_row.advisor_id
    probation_profiles = [
        profile
        for profile in AdvisingStudentProfile.objects.filter(advisor_id=advisor_id).only(
            "pk",
            "is_on_probation",
            "probation_label",
        )
        if _profile_is_probation_advisee(profile)
    ]
    probation_count = len(probation_profiles)
    if probation_count == 0:
        return {
            "probation_yes": "",
            "probation_no": "",
            "probation_note": "No probation advisees in the current audit pool.",
            "probation_count": 0,
            "all_have_evidence": True,
            "missing_count": 0,
        }

    missing_count = sum(
        1
        for profile in probation_profiles
        if not profile_has_probation_evidence_for_audit(profile, run)
    )
    if missing_count == 0:
        return {
            "probation_yes": "✓",
            "probation_no": "",
            "probation_note": (
                "Official probation undertaking evidence on file for all probation advisees."
            ),
            "probation_count": probation_count,
            "all_have_evidence": True,
            "missing_count": 0,
        }

    return {
        "probation_yes": "",
        "probation_no": "X",
        "probation_note": (
            "Probation undertaking evidence missing for one or more probation advisees."
        ),
        "probation_count": probation_count,
        "all_have_evidence": False,
        "missing_count": missing_count,
    }


def advising_session_missing_for_samples(advisor_row) -> bool:
    run = advisor_row.run
    for sample in advisor_row.sample_rows.all():
        profile = _sample_profile(advisor_row, sample)
        if not profile:
            continue
        if not find_advising_session_evidence(profile, run):
            return True
    return False


def probation_evidence_missing_for_advisor_row(advisor_row) -> bool:
    summary = probation_evidence_summary_for_advisor_row(advisor_row)
    return bool(summary.get("probation_count")) and bool(summary.get("missing_count"))


def mixing_undertaking_missing_for_sampled_advisees(advisor_row) -> bool:
    run = advisor_row.run
    for sample in advisor_row.sample_rows.all():
        profile = _sample_profile(advisor_row, sample)
        if not profile or not student_has_mixing_status(profile):
            continue
        if not find_level_mixing_undertaking_evidence(profile, run):
            return True
    return False


def level_mixing_evidence_notes_for_sample(sample, run) -> str:
    profile = sample.profile
    if not profile or not student_has_mixing_status(profile):
        return ""
    evidence = find_level_mixing_undertaking_evidence(profile, run)
    if not evidence:
        return ""
    if evidence.student_signed:
        return "Student-signed level-mixing undertaking on file."
    return "Advisor-signed level-mixing undertaking on file."
