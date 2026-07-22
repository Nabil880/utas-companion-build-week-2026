"""Detect and quarantine parser-produced invigilator name fragments."""

from __future__ import annotations

import re
from dataclasses import dataclass

from apps.exams_invigilation.services.staff_matching import normalize_invigilator_name

ACTION_USE = "USE"
ACTION_CLEAN = "CLEAN"
ACTION_QUARANTINE = "QUARANTINE"

# Short lowercase particles that may legitimately precede a title in some names.
_JUNK_PREFIX_WHITELIST = frozenset({"van", "de", "al", "el", "bin", "ibn", "abu", "mac", "mc"})

_TITLE_TOKEN_RE = re.compile(r"^(?:mr|ms|mrs|dr|prof|eng)\.?", re.IGNORECASE)

_JUNK_BEFORE_TITLE_RE = re.compile(
    r"^(?P<junk>[a-z]{2,5})\s+((?:Mr|Ms|Mrs|Dr|Prof|Eng)\.?\s*.+)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class InvigilatorRawNameAssessment:
    raw_name: str
    effective_name: str
    action: str
    reason: str

    @property
    def quarantined(self) -> bool:
        return self.action == ACTION_QUARANTINE


def is_single_token_raw_name(raw_name: str) -> bool:
    """True for a bare demo fragment, not a complete multi-token staff name."""
    tokens = normalize_invigilator_name(raw_name).split()
    substantial = [token.rstrip(".") for token in tokens if len(token.rstrip(".")) > 2]
    if len(substantial) >= 2:
        return False
    if len(substantial) == 1:
        has_initial = any(len(token.rstrip(".")) == 1 for token in tokens)
        if has_initial:
            return False
    return len(substantial) <= 1


def _looks_like_title_token(token: str) -> bool:
    return bool(_TITLE_TOKEN_RE.match(token.rstrip()))


def _strip_junk_prefix(raw_name: str) -> tuple[str, str]:
    text = (raw_name or "").strip()
    if not text:
        return text, ""

    match = _JUNK_BEFORE_TITLE_RE.match(text)
    if not match:
        return text, ""

    junk = match.group("junk")
    if junk.casefold() in _JUNK_PREFIX_WHITELIST:
        return text, ""

    remainder = match.group(2).strip()
    if not remainder or not _looks_like_title_token(remainder.split()[0]):
        return text, ""

    return remainder, f"removed junk prefix {junk!r} before title token"


def assess_invigilator_raw_name(raw_name: str) -> InvigilatorRawNameAssessment:
    raw = (raw_name or "").strip()
    if not raw:
        return InvigilatorRawNameAssessment(
            raw_name=raw_name or "",
            effective_name="",
            action=ACTION_QUARANTINE,
            reason="empty name",
        )

    if is_single_token_raw_name(raw):
        return InvigilatorRawNameAssessment(
            raw_name=raw,
            effective_name="",
            action=ACTION_QUARANTINE,
            reason="single-token surname fragment",
        )

    cleaned, clean_reason = _strip_junk_prefix(raw)
    if cleaned != raw and cleaned:
        return InvigilatorRawNameAssessment(
            raw_name=raw,
            effective_name=cleaned,
            action=ACTION_CLEAN,
            reason=clean_reason,
        )

    return InvigilatorRawNameAssessment(
        raw_name=raw,
        effective_name=raw,
        action=ACTION_USE,
        reason="",
    )
