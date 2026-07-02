"""Shared surname-anchor and weak-token safety checks for invigilation staff matching."""

from __future__ import annotations

import re

from apps.exams_invigilation.services.staff_matching import (
    _expanded_name_tokens,
    _token_spelling_variants,
    normalize_invigilator_name,
)

WEAK_NAME_TOKENS = {
    "al",
    "ali",
    "ahmed",
    "mohammed",
    "mohammad",
    "mohamed",
    "kumar",
    "said",
    "nasser",
    "khamis",
    "abdul",
    "rahman",
    "hamed",
    "hamood",
    "hamoud",
    "rashid",
    "riyami",
    "raja",
    "krishnan",
    "salim",
    "noor",
    "abdullah",
}

NAME_TOKEN_PAIRS = (
    ("sidari", "sidairi"),
    ("omairi", "umairi"),
    ("anita", "anitha"),
    ("nassir", "nasser"),
    ("nasib", "naseeb"),
    ("sivaraja", "siva"),
)

COMPOUND_NAME_SPLITS = (
    ("paulraj", ("paul", "raj")),
    ("abdulrahim", ("abdul", "rahim")),
    ("abdulrahman", ("abdul", "rahman")),
)

_GLUED_TITLE_RE = re.compile(r"^(dr|mr|ms|mrs|prof)\.?", re.IGNORECASE)

INCORRECT_ALIAS_DISABLE_NOTE = (
    "Disabled: incorrect token-only match; surname anchor does not match profile."
)


def _known_pair_overlap(left: set[str], right: set[str]) -> set[str]:
    hits: set[str] = set()
    for left_token, right_token in NAME_TOKEN_PAIRS:
        if left_token in left and right_token in right:
            hits.update({left_token, right_token})
        if right_token in left and left_token in right:
            hits.update({left_token, right_token})
    return hits


def _token_core(token: str) -> str:
    match = _GLUED_TITLE_RE.match(token)
    if match and len(token) > match.end():
        return token[match.end() :]
    return token


def expanded_profile_tokens(profile_name: str) -> set[str]:
    tokens = set(_expanded_name_tokens(profile_name))
    for token in list(tokens):
        tokens |= _token_spelling_variants(token)
        lowered = token.casefold()
        for compound, parts in COMPOUND_NAME_SPLITS:
            if lowered == compound:
                tokens.update(parts)
            elif lowered.startswith(compound) and len(lowered) > len(compound):
                tokens.add(lowered[len(compound) :])
        core = _token_core(token)
        if core:
            tokens.add(core)
    return tokens


def surname_anchors(raw_name: str) -> set[str]:
    anchors: set[str] = set()
    for token in normalize_invigilator_name(raw_name).split():
        for piece in token.replace("-", " ").split():
            if len(piece) >= 6 and piece not in WEAK_NAME_TOKENS:
                anchors.add(piece)
    return anchors


def surname_anchor_ok(raw_name: str, profile_name: str) -> bool:
    """Require long raw surname tokens to appear in the candidate profile name."""
    anchors = surname_anchors(raw_name)
    if not anchors:
        return True
    profile_tokens = expanded_profile_tokens(profile_name)
    for anchor in anchors:
        if anchor in profile_tokens:
            continue
        if _known_pair_overlap({anchor}, profile_tokens):
            continue
        compound_match = any(
            anchor == compound and set(parts) <= profile_tokens
            for compound, parts in COMPOUND_NAME_SPLITS
        )
        if compound_match:
            continue
        prefix_match = any(
            len(anchor) >= 5
            and len(profile_token) >= 4
            and (anchor.startswith(profile_token) or profile_token.startswith(anchor))
            and min(len(anchor), len(profile_token)) / max(len(anchor), len(profile_token)) >= 0.5
            for profile_token in profile_tokens
        )
        if prefix_match:
            continue
        return False
    return True


def has_only_weak_token_overlap(raw_name: str, profile_name: str) -> bool:
    """True when names share only common weak tokens (e.g. Al, Mohammed, Nasser)."""
    raw_tokens = set(normalize_invigilator_name(raw_name).split())
    profile_tokens = expanded_profile_tokens(profile_name)
    overlap = raw_tokens & profile_tokens
    if not overlap:
        return False
    distinctive = {token for token in overlap if token not in WEAK_NAME_TOKENS and len(token) > 2}
    return not distinctive


def is_unsafe_token_only_match(raw_name: str, profile_name: str) -> bool:
    """Block auto/bulk/reconciliation confirmation for surname-mismatched weak-token matches."""
    if not surname_anchor_ok(raw_name, profile_name):
        return True
    return has_only_weak_token_overlap(raw_name, profile_name)
