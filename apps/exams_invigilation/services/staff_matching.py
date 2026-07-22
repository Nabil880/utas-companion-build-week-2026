from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from apps.accounts.committee_reconciliation import _profiles_for_name, normalize_person_name
from apps.accounts.models import StaffProfile
from apps.exams_invigilation.models import InvigilationCycle

BULK_CONFIRM_THRESHOLD = 0.85

_GLUED_TITLE_PREFIX_RE = re.compile(
    r"\b(dr|mr|ms|mrs|prof|eng|ar)\.(?=[A-Za-z])",
    re.IGNORECASE,
)

_HYPHEN_AL_PREFIX_RE = re.compile(r"^al[-](.+)$", re.IGNORECASE)

_SPELLING_VARIANT_PAIRS = (
    ("oo", "ou"),
    ("ou", "oo"),
    ("ei", "ie"),
    ("ph", "f"),
)


@dataclass
class StaffMatchResult:
    status: str
    profile_id: int | None = None


@dataclass
class StaffCandidate:
    profile_id: int
    name: str
    unit: str
    branch: str
    score: float
    reason: str
    email: str = ""

    def confidence_label(self) -> str:
        if self.score >= 1.0:
            return "Exact match"
        if self.score >= BULK_CONFIRM_THRESHOLD:
            return "High confidence"
        if self.score >= 0.7:
            return "Moderate"
        return "Low"

    def to_dict(self, *, is_only_high_confidence: bool = False) -> dict:
        return {
            "profile_id": self.profile_id,
            "name": self.name,
            "unit": self.unit,
            "branch": self.branch,
            "email": self.email,
            "score": self.score,
            "score_percent": int(round(self.score * 100)),
            "confidence_label": self.confidence_label(),
            "reason": self.reason,
            "is_only_high_confidence": is_only_high_confidence,
        }


def _preprocess_invigilator_name_text(name: str) -> str:
    """Split glued title prefixes (Ms.DemoDelta) before shared person-name normalization."""
    text = unicodedata.normalize("NFKC", name or "")
    text = text.replace("\ufffd", " ")
    return _GLUED_TITLE_PREFIX_RE.sub(r"\1. ", text)


def normalize_invigilator_name(name: str) -> str:
    return normalize_person_name(_preprocess_invigilator_name_text(name))


def invigilator_identity_key(name: str) -> str:
    """Canonical identity key for equivalent raw-name variants within a cycle."""
    return normalize_invigilator_name(name) or (name or "").strip().casefold()


def _token_spelling_variants(token: str) -> set[str]:
    variants = {token}
    if not token:
        return variants
    for source, target in _SPELLING_VARIANT_PAIRS:
        if source in token:
            variants.add(token.replace(source, target))
    return variants


def _split_al_compound_tokens(tokens: list[str]) -> set[str]:
    """Expand tokens like altoubi → al, toubi and al-naabi → al, naabi for variant matching."""
    expanded: set[str] = set()
    for token in tokens:
        expanded.add(token)
        expanded |= _token_spelling_variants(token)
        hyphenless = token.replace("-", "")
        if hyphenless and hyphenless != token:
            expanded.add(hyphenless)
        if "-" in token:
            for part in token.split("-"):
                if part:
                    expanded.add(part)
                    expanded |= _token_spelling_variants(part)
        if token.startswith("al") and len(token) > 3:
            suffix = token[2:].lstrip("-")
            if suffix:
                expanded.add("al")
                expanded.add(suffix)
                expanded |= _token_spelling_variants(suffix)
        al_hyphen = _HYPHEN_AL_PREFIX_RE.match(token)
        if al_hyphen:
            suffix = al_hyphen.group(1)
            expanded.add("al")
            expanded.add(suffix)
            expanded |= _token_spelling_variants(suffix)
    return expanded


def _name_tokens(name: str) -> set[str]:
    normalized = normalize_person_name(name)
    raw_tokens = [token for token in normalized.split() if len(token) > 1]
    return _split_al_compound_tokens(raw_tokens)


def _expanded_name_tokens(name: str) -> set[str]:
    return _name_tokens(name)


def _digits_only(value: str) -> str:
    return re.sub(r"\D+", "", value or "")


def _token_overlap_score(target_tokens: set[str], profile_tokens: set[str]) -> tuple[float, str]:
    if not target_tokens or not profile_tokens:
        return 0.0, ""
    overlap = target_tokens & profile_tokens
    if not overlap:
        return 0.0, ""
    score = min(0.8, 0.35 + 0.12 * len(overlap))
    return score, f"Shared name tokens: {', '.join(sorted(overlap))}"


def match_staff_name(name: str) -> StaffMatchResult:
    cleaned = (name or "").strip()
    if not cleaned:
        return StaffMatchResult(status="UNMATCHED")
    candidates = _profiles_for_name(cleaned)
    if not candidates:
        return StaffMatchResult(status="UNMATCHED")
    if len(candidates) > 1:
        return StaffMatchResult(status="AMBIGUOUS")
    return StaffMatchResult(status="MATCHED", profile_id=candidates[0].pk)


def _profile_in_cycle_scope(profile: StaffProfile, cycle: InvigilationCycle | None) -> bool:
    if cycle is None:
        return True
    from apps.exams_invigilation.scope import profile_matches_cycle_scope

    return profile_matches_cycle_scope(profile, cycle)


def _profile_in_staff_search_scope(profile: StaffProfile, cycle: InvigilationCycle | None) -> bool:
    """Cycle scope first; allow same-branch Engineering staff for supplemental duty matching."""
    if _profile_in_cycle_scope(profile, cycle):
        return True
    if cycle is None:
        return True
    cycle_branch = (cycle.branch or "").strip()
    profile_branch = (profile.branch or "").strip()
    if not cycle_branch or not profile_branch or cycle_branch != profile_branch:
        return False
    department = (profile.department or "").strip().casefold()
    if "engineering" in department:
        return True
    unit = (profile.unit or "").strip().casefold()
    return any(
        marker in unit
        for marker in (
            "engineering",
            "mechanical",
            "electrical",
            "electronics",
            "computer",
            "civil",
            "architectural",
            "chemical",
        )
    )


def _score_profile_for_raw_name(
    *,
    cleaned: str,
    target: str,
    target_tokens: set[str],
    mobile_digits: str,
    profile: StaffProfile,
) -> tuple[float, str]:
    profile_norm = normalize_person_name(profile.name)
    if not profile_norm:
        return 0.0, ""
    score = 0.0
    reason = ""
    if profile_norm == target:
        score = 1.0
        reason = "Exact normalized name match"
    elif target and (target in profile_norm or profile_norm in target):
        score = 0.85
        reason = "Substring name match"
    else:
        profile_tokens = _expanded_name_tokens(profile.name)
        token_score, token_reason = _token_overlap_score(target_tokens, profile_tokens)
        if token_score > score:
            score = token_score
            reason = token_reason
    if mobile_digits and profile.user_id:
        username_digits = _digits_only(profile.user.username)
        if mobile_digits and mobile_digits[-4:] == username_digits[-4:]:
            score = max(score, 0.7)
            reason = reason or "Mobile suffix hint"
    if profile.email and cleaned.casefold() in profile.email.casefold():
        score = max(score, 0.92)
        reason = reason or "Email hint in raw name"
    return score, reason


def _candidate_from_profile(profile: StaffProfile, *, score: float, reason: str) -> StaffCandidate:
    return StaffCandidate(
        profile_id=profile.pk,
        name=profile.name,
        unit=profile.unit or "",
        branch=profile.branch or "",
        email=profile.email or "",
        score=score,
        reason=reason,
    )


def suggest_staff_candidates(
    name: str,
    *,
    cycle: InvigilationCycle | None = None,
    mobile: str = "",
    limit: int = 5,
) -> list[StaffCandidate]:
    """Return ranked StaffProfile suggestions for a raw invigilator name."""
    cleaned = (name or "").strip()
    if not cleaned:
        return []

    exact = _profiles_for_name(cleaned)
    if len(exact) == 1:
        profile = exact[0]
        if _profile_in_cycle_scope(profile, cycle):
            return [
                _candidate_from_profile(profile, score=1.0, reason="Exact normalized name match"),
            ]

    target = normalize_person_name(cleaned)
    target_tokens = _expanded_name_tokens(cleaned)
    mobile_digits = _digits_only(mobile)
    scored: dict[int, StaffCandidate] = {}

    for profile in StaffProfile.objects.select_related("user").all():
        if not _profile_in_cycle_scope(profile, cycle):
            continue
        score, reason = _score_profile_for_raw_name(
            cleaned=cleaned,
            target=target,
            target_tokens=target_tokens,
            mobile_digits=mobile_digits,
            profile=profile,
        )
        if score <= 0:
            continue
        existing = scored.get(profile.pk)
        if existing and existing.score >= score:
            continue
        scored[profile.pk] = _candidate_from_profile(profile, score=score, reason=reason)

    if len(exact) > 1:
        for profile in exact:
            if profile.pk not in scored and _profile_in_cycle_scope(profile, cycle):
                scored[profile.pk] = _candidate_from_profile(
                    profile,
                    score=0.75,
                    reason="Ambiguous exact normalized match",
                )

    return sorted(scored.values(), key=lambda item: (-item.score, item.name.casefold()))[:limit]


def _search_query_tokens(query: str) -> set[str]:
    preprocessed = _preprocess_invigilator_name_text(query)
    return _expanded_name_tokens(preprocessed)


def search_staff_profiles(
    query: str,
    *,
    cycle: InvigilationCycle | None = None,
    limit: int = 20,
) -> list[StaffCandidate]:
    """Search in-scope StaffProfile records for manual Head matching."""
    cleaned = (query or "").strip()
    if not cleaned:
        return []

    preprocessed = _preprocess_invigilator_name_text(cleaned)
    q_fold = preprocessed.casefold()
    q_norm = normalize_person_name(preprocessed)
    q_tokens = _search_query_tokens(cleaned)
    scored: dict[int, StaffCandidate] = {}

    for profile in StaffProfile.objects.select_related("user").all():
        if not _profile_in_staff_search_scope(profile, cycle):
            continue
        score = 0.0
        reason = ""

        if profile.email and q_fold in profile.email.casefold():
            score = max(score, 0.98)
            reason = "Email match"
        if profile.user_id and q_fold in profile.user.username.casefold():
            score = max(score, 0.95)
            reason = reason or "Username match"
        if profile.user_id and profile.user.email and q_fold in profile.user.email.casefold():
            score = max(score, 0.98)
            reason = reason or "User email match"

        profile_norm = normalize_person_name(profile.name)
        if q_norm and profile_norm:
            if profile_norm == q_norm:
                score = max(score, 1.0)
                reason = "Exact normalized name match"
            elif q_norm in profile_norm or profile_norm in q_norm:
                score = max(score, 0.9)
                reason = reason or "Name substring match"
            elif q_fold in profile.name.casefold() or q_fold in _preprocess_invigilator_name_text(profile.name).casefold():
                score = max(score, 0.88)
                reason = reason or "Display name match"

        if profile.user_id:
            user = profile.user
            user_name = " ".join(
                part for part in [user.first_name, user.last_name, user.get_full_name()] if part
            ).strip()
            if user_name and q_fold in user_name.casefold():
                score = max(score, 0.86)
                reason = reason or "User name match"

        profile_tokens = _expanded_name_tokens(profile.name)
        token_score, token_reason = _token_overlap_score(q_tokens, profile_tokens)
        if token_score > score:
            score = token_score
            reason = token_reason

        if score <= 0:
            continue
        scored[profile.pk] = _candidate_from_profile(profile, score=score, reason=reason)

    return sorted(scored.values(), key=lambda item: (-item.score, item.name.casefold()))[:limit]
