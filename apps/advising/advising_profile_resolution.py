"""
Resolve a single canonical AdvisingStudentProfile per student_id when multiple advisor-scoped
profiles exist (unique constraint is per advisor + student_id).

Root cause of duplicates: each advisor gets their own row via transcript import; the same student
can appear under several advisors, producing multiple rows with the same student_id.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from django.utils import timezone

from apps.advising.models import AdvisingStudentProfile, CurriculumPlan


def get_active_curriculum_plan_for_specialization(specialization: str) -> CurriculumPlan | None:
    spec = (specialization or "").strip()
    if not spec:
        return None
    return (
        CurriculumPlan.objects.filter(active=True, specialization=spec)
        .order_by("-updated_at", "-pk")
        .first()
    )


def profile_is_valid_for_projection(profile: AdvisingStudentProfile) -> tuple[bool, str]:
    """
    A profile is usable for projection generation / v2 preflight when it has a non-empty
    specialization, an active curriculum plan for that specialization, and a transcript artifact.
    """
    spec = (profile.specialization or "").strip()
    if not spec:
        return False, "no_specialization"
    plan = get_active_curriculum_plan_for_specialization(spec)
    if not plan:
        return False, "no_active_plan"
    if not profile.latest_transcript_artifact_id:
        return False, "no_transcript_artifact"
    return True, ""


def _recency_sort_key(profile: AdvisingStudentProfile) -> tuple[datetime, datetime, int]:
    tz = timezone.get_current_timezone()
    base = datetime.min.replace(tzinfo=tz)
    u = profile.updated_at if profile.updated_at else base
    art = profile.latest_transcript_artifact
    ac = art.created_at if art and getattr(art, "created_at", None) else base
    return (u, ac, profile.pk)


@dataclass(frozen=True)
class AdvisingProfileCandidateInfo:
    profile_pk: int
    advisor_id: int | None
    student_id: str
    specialization: str
    is_valid_for_projection: bool
    invalid_reason: str
    has_transcript_artifact: bool
    has_active_plan_for_spec: bool
    updated_at_iso: str


def _candidate_info(profile: AdvisingStudentProfile) -> AdvisingProfileCandidateInfo:
    ok, reason = profile_is_valid_for_projection(profile)
    spec = (profile.specialization or "").strip()
    has_plan = bool(get_active_curriculum_plan_for_specialization(spec)) if spec else False
    return AdvisingProfileCandidateInfo(
        profile_pk=profile.pk,
        advisor_id=profile.advisor_id,
        student_id=(profile.student_id or "").strip(),
        specialization=spec,
        is_valid_for_projection=ok,
        invalid_reason=reason if not ok else "",
        has_transcript_artifact=bool(profile.latest_transcript_artifact_id),
        has_active_plan_for_spec=has_plan,
        updated_at_iso=profile.updated_at.isoformat() if profile.updated_at else "",
    )


@dataclass
class ActiveAdvisingProfileResolution:
    status: Literal["resolved", "no_valid", "ambiguous"]
    student_id: str
    resolved: AdvisingStudentProfile | None
    candidates: list[AdvisingProfileCandidateInfo] = field(default_factory=list)
    ignored_invalid: list[AdvisingProfileCandidateInfo] = field(default_factory=list)
    superseded_valid: list[AdvisingProfileCandidateInfo] = field(default_factory=list)
    ambiguity_detail: str = ""


def resolve_active_advising_profile(
    *,
    student_id: str,
    specialization: str | None = None,
) -> ActiveAdvisingProfileResolution:
    """
    Pick one profile for deployment checks and preflight.

    - Prefer profiles that pass ``profile_is_valid_for_projection``.
    - Among valid profiles with different specializations (active plans), report *ambiguous* unless
      ``specialization`` disambiguates (exact match on stored specialization string).
    - Among valid profiles with the same specialization, pick the most recently updated, then newest
      transcript artifact, then highest pk.
    - Invalid profiles are listed in ``ignored_invalid``; non-winning valid profiles in
      ``superseded_valid``.
    """
    sid = (student_id or "").strip()
    out = ActiveAdvisingProfileResolution(status="no_valid", student_id=sid, resolved=None)
    if not sid:
        out.ambiguity_detail = "empty student_id"
        return out

    profiles = list(
        AdvisingStudentProfile.objects.filter(student_id=sid)
        .select_related("latest_transcript_artifact", "advisor")
        .order_by("pk")
    )
    if not profiles:
        out.ambiguity_detail = "no AdvisingStudentProfile rows for this student_id"
        return out

    candidates = [_candidate_info(p) for p in profiles]
    out.candidates = candidates

    spec_filter = (specialization or "").strip() or None

    valid_profiles: list[AdvisingStudentProfile] = []
    invalid_infos: list[AdvisingProfileCandidateInfo] = []
    for p in profiles:
        ok, _ = profile_is_valid_for_projection(p)
        info = _candidate_info(p)
        if ok:
            valid_profiles.append(p)
        else:
            invalid_infos.append(info)

    if spec_filter:
        valid_profiles = [p for p in valid_profiles if (p.specialization or "").strip() == spec_filter]

    out.ignored_invalid = invalid_infos

    if not valid_profiles:
        out.status = "no_valid"
        out.ambiguity_detail = "no profile with specialization, active plan, and transcript artifact"
        return out

    distinct_specs = {(p.specialization or "").strip() for p in valid_profiles if (p.specialization or "").strip()}
    if len(distinct_specs) > 1 and not spec_filter:
        specs_sorted = ", ".join(sorted(distinct_specs))
        out.status = "ambiguous"
        out.ambiguity_detail = (
            f"multiple valid profiles disagree on specialization (active plans): {specs_sorted}"
        )
        return out

    best = max(valid_profiles, key=_recency_sort_key)
    superseded = [_candidate_info(p) for p in valid_profiles if p.pk != best.pk]

    out.status = "resolved"
    out.resolved = best
    out.superseded_valid = superseded
    return out


def list_student_ids_with_multiple_profiles() -> list[str]:
    """Distinct student_id values that have more than one AdvisingStudentProfile row."""
    from django.db.models import Count

    rows = (
        AdvisingStudentProfile.objects.values("student_id")
        .annotate(c=Count("id"))
        .filter(c__gt=1)
        .values_list("student_id", flat=True)
    )
    return sorted({(s or "").strip() for s in rows if s})
