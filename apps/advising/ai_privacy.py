"""
De-identification for Advising AI outbound packets (Phase AI-7B).

Redaction applies only to data sent to the LLM. Stored transcripts and profile rows are unchanged.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings

_REDACTED = "[REDACTED]"
_STUDENT_REF_PREFIX = "ADVISING_PROFILE_"

# Label-based transcript redaction (case-insensitive).
_LABEL_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"Student\s+No\s*:\s*[A-Za-z0-9\-/]+", re.I), f"Student No : {_REDACTED}"),
    (re.compile(r"Student\s+ID\s*:\s*[A-Za-z0-9\-/]+", re.I), f"Student ID : {_REDACTED}"),
    (re.compile(r"Student\s+Name\s*:\s*[^\n]+", re.I), f"Student Name : {_REDACTED}"),
    (re.compile(r"Birth\s+Date\s*:\s*[0-9]{2}[-/][0-9]{2}[-/][0-9]{4}", re.I), f"Birth Date : {_REDACTED}"),
    (re.compile(r"Date\s+of\s+Birth\s*:\s*[^\n]+", re.I), f"Date of Birth : {_REDACTED}"),
    (re.compile(r"Civil\s+ID\s*:\s*[A-Za-z0-9\-/]+", re.I), f"Civil ID : {_REDACTED}"),
    (re.compile(r"National\s+ID\s*:\s*[A-Za-z0-9\-/]+", re.I), f"National ID : {_REDACTED}"),
    (re.compile(r"Gender\s*:\s*[^\n]+", re.I), f"Gender : {_REDACTED}"),
)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"\b(?:\+?968)?[\s\-]?\d{4}[\s\-]?\d{4}\b|\b\d{8,12}\b")
_UTAS_STUDENT_ID_RE = re.compile(r"\b[0-9]{1,2}[A-Za-z][0-9]{4,6}\b")
_DOB_INLINE_RE = re.compile(r"\b\d{2}[-/]\d{2}[-/]\d{4}\b")

# "Student Ahmed …" style leaks from the model.
_STUDENT_NAME_LEAD_RE = re.compile(
    r"\bStudent\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3}\b",
    re.UNICODE,
)


def advising_student_ref(profile_id: int) -> str:
    return f"{_STUDENT_REF_PREFIX}{int(profile_id)}"


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _max_transcript_chars() -> int:
    return max(2000, int(getattr(settings, "ADVISING_AI_MAX_TRANSCRIPT_CHARS", 12_000)))


@dataclass(frozen=True)
class AdvisingIdentifierContext:
    """Known identifiers to strip from outbound AI text and inbound model output."""

    student_ref: str
    literal_tokens: frozenset[str] = field(default_factory=frozenset)
    name_part_tokens: frozenset[str] = field(default_factory=frozenset)


def build_identifier_context(
    *,
    profile_id: int,
    student_id: str = "",
    student_name: str = "",
    birth_date: str = "",
    gender: str = "",
    parsed_summary: dict | None = None,
    artifact_original_name: str = "",
) -> AdvisingIdentifierContext:
    parsed = parsed_summary or {}
    literals: set[str] = set()
    name_parts: set[str] = set()

    for raw in (
        student_id,
        student_name,
        birth_date,
        gender,
        parsed.get("student_id"),
        parsed.get("student_name"),
        parsed.get("birth_date"),
        parsed.get("gender"),
        artifact_original_name,
    ):
        text = _clean(raw)
        if not text:
            continue
        literals.add(text)
        if "@" not in text and len(text) >= 4:
            literals.add(text.replace("-", "").replace("/", ""))
        for part in re.split(r"[\s,]+", text):
            part = part.strip("._-")
            if len(part) >= 3 and part.isalpha():
                name_parts.add(part.lower())

    return AdvisingIdentifierContext(
        student_ref=advising_student_ref(profile_id),
        literal_tokens=frozenset(literals),
        name_part_tokens=frozenset(name_parts),
    )


def redact_student_identifiers(text: str, ctx: AdvisingIdentifierContext) -> str:
    """Remove direct identifiers from a string destined for the AI provider."""
    if not text:
        return ""
    out = str(text)
    for pattern, replacement in _LABEL_PATTERNS:
        out = pattern.sub(replacement, out)
    out = _EMAIL_RE.sub(_REDACTED, out)
    out = _PHONE_RE.sub(_REDACTED, out)
    out = _UTAS_STUDENT_ID_RE.sub(_REDACTED, out)
    out = _DOB_INLINE_RE.sub(_REDACTED, out)
    for token in sorted(ctx.literal_tokens, key=len, reverse=True):
        if len(token) < 4:
            continue
        out = re.sub(re.escape(token), _REDACTED, out, flags=re.IGNORECASE)
    for part in ctx.name_part_tokens:
        if len(part) < 3:
            continue
        out = re.sub(rf"\b{re.escape(part)}\b", _REDACTED, out, flags=re.IGNORECASE)
    out = _STUDENT_NAME_LEAD_RE.sub("the student", out)
    return out


def sanitize_transcript_text_for_ai(
    transcript_text: str,
    *,
    ctx: AdvisingIdentifierContext,
) -> str:
    """De-identified transcript evidence for the AI packet (academic rows preserved)."""
    redacted = redact_student_identifiers(transcript_text or "", ctx)
    cap = _max_transcript_chars()
    if len(redacted) > cap:
        redacted = redacted[: cap - 1].rsplit("\n", 1)[0] + "\n…"
    return redacted


def sanitize_ai_output_text(text: str, ctx: AdvisingIdentifierContext) -> str:
    """Strip accidental identifiers from model-authored strings before staff display."""
    if not text:
        return ""
    cleaned = redact_student_identifiers(str(text), ctx)
    cleaned = re.sub(
        rf"\b{re.escape(ctx.student_ref)}\b",
        "this advisee",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\bthe advisee\b", "this advisee", cleaned, flags=re.IGNORECASE)
    return cleaned


def _redact_mapping_outbound(value: Any, ctx: AdvisingIdentifierContext) -> Any:
    if isinstance(value, str):
        return redact_student_identifiers(value, ctx)
    if isinstance(value, list):
        return [_redact_mapping_outbound(item, ctx) for item in value]
    if isinstance(value, dict):
        return {key: _redact_mapping_outbound(item, ctx) for key, item in value.items()}
    return value


def redact_outbound_packet(packet: dict[str, Any], ctx: AdvisingIdentifierContext) -> dict[str, Any]:
    """Deep-redact any string fields in an outbound bundle (defense in depth)."""
    redacted = _redact_mapping_outbound(packet, ctx)
    if isinstance(redacted, dict):
        redacted.pop("student_id", None)
        redacted.pop("student_name", None)
        redacted.pop("birth_date", None)
        redacted.pop("gender", None)
        redacted.pop("email", None)
        redacted.pop("phone", None)
        redacted.pop("civil_id", None)
    return redacted if isinstance(redacted, dict) else packet


_DECISION_BOUNDARIES = (
    "The deterministic advising rule engine is the source of truth. "
    "AI output is decision-support only: explain patterns, risks, talking points, and evidence gaps. "
    "Do not make final eligibility or progression decisions. "
    "Do not invent grades, rules, or policy outcomes. "
    "Refer to the learner as 'the student' or 'this advisee' — never use personal names or student numbers."
)


def build_deidentified_advising_ai_packet(
    *,
    profile_id: int,
    student_id: str,
    student_name: str,
    parsed_summary: dict,
    academic_bundle: dict[str, Any],
    transcript_text: str,
    artifact_original_name: str = "",
) -> dict[str, Any]:
    """
    Merge structured advising evidence with de-identified transcript text for OpenAI.

    ``academic_bundle`` is the structured evaluation/history payload from ``AdvisingAIContextBuilder``.
    """
    ctx = build_identifier_context(
        profile_id=profile_id,
        student_id=student_id,
        student_name=student_name,
        birth_date=str(parsed_summary.get("birth_date") or ""),
        gender=str(parsed_summary.get("gender") or ""),
        parsed_summary=parsed_summary,
        artifact_original_name=artifact_original_name,
    )
    transcript_evidence = sanitize_transcript_text_for_ai(transcript_text, ctx=ctx)

    packet: dict[str, Any] = {
        "student_ref": ctx.student_ref,
        "decision_boundaries": _DECISION_BOUNDARIES,
        "transcript_evidence": transcript_evidence,
        **academic_bundle,
    }
    # Normalize legacy key if present.
    if "student_basics" in packet and isinstance(packet["student_basics"], dict):
        basics = dict(packet["student_basics"])
        basics.pop("student_reference", None)
        basics["student_ref"] = ctx.student_ref
        packet["student_basics"] = basics
    elif "student_reference" in packet:
        packet.pop("student_reference", None)
        packet.setdefault("student_ref", ctx.student_ref)

    return redact_outbound_packet(packet, ctx)


_COURSE_CODE_HINT_RE = re.compile(r"\b[A-Z]{2,5}\d{3,4}\b")
_GRADE_ROW_HINT_RE = re.compile(r"\b[0-9]+\s+[A-F][+-]?\s+[0-9]", re.I)


def packet_contains_leaked_identifiers(
    packet: dict[str, Any],
    ctx: AdvisingIdentifierContext,
) -> bool:
    """Return True if outbound packet still appears to contain known identifier literals."""
    blob = json.dumps(packet, default=str).lower()
    for token in ctx.literal_tokens:
        t = str(token).strip().lower()
        if len(t) >= 4 and t in blob and _REDACTED.lower() not in t:
            return True
    for part in ctx.name_part_tokens:
        if len(part) >= 4 and re.search(rf"\b{re.escape(part)}\b", blob):
            return True
    if _EMAIL_RE.search(blob):
        return True
    return False


def build_advising_ai_privacy_summary(
    *,
    ctx: AdvisingIdentifierContext,
    transcript_text: str,
    deidentified_packet: dict[str, Any],
    artifact_original_name: str = "",
    source_student_id: str = "",
    source_student_name: str = "",
    source_email: str = "",
    source_phone: str = "",
    source_dob: str = "",
) -> dict[str, Any]:
    """
    Safe metadata for job traceability — no names, IDs, emails, transcript text, or filenames.
    """
    raw_transcript = transcript_text or ""
    sent_transcript = ""
    if isinstance(deidentified_packet, dict):
        sent_transcript = str(deidentified_packet.get("transcript_evidence") or "")
    cap = _max_transcript_chars()
    warnings: list[str] = []
    if packet_contains_leaked_identifiers(deidentified_packet, ctx):
        warnings.append("outbound_packet_may_contain_identifier_literals")
    if len(raw_transcript) > cap:
        warnings.append("transcript_truncated_for_ai_packet")
    academic_hint = bool(
        _COURSE_CODE_HINT_RE.search(sent_transcript)
        or _GRADE_ROW_HINT_RE.search(sent_transcript)
        or _COURSE_CODE_HINT_RE.search(json.dumps(deidentified_packet.get("history_summary") or {}, default=str))
    )
    sid = _clean(source_student_id)
    sname = _clean(source_student_name)
    email = _clean(source_email)
    phone = _clean(source_phone)
    dob = _clean(source_dob)
    fname = _clean(artifact_original_name)
    return {
        "student_name_removed": bool(sname) and sname.lower() not in sent_transcript.lower(),
        "student_id_removed": bool(sid) and sid.lower() not in sent_transcript.lower(),
        "email_removed": bool(email) and email.lower() not in sent_transcript.lower(),
        "phone_removed": bool(phone) and phone not in sent_transcript,
        "dob_removed": bool(dob) and dob not in sent_transcript,
        "filename_identifiers_removed": bool(fname) and fname.lower() not in json.dumps(deidentified_packet, default=str).lower(),
        "transcript_chars_before_redaction": len(raw_transcript),
        "transcript_chars_sent_to_ai": len(sent_transcript),
        "transcript_truncated": len(raw_transcript) > cap,
        "academic_rows_preserved_hint": academic_hint,
        "redaction_warnings": warnings,
    }


_FORBIDDEN_ADMIN_DIAG_KEYS: frozenset[str] = frozenset(
    {
        "messages",
        "transcript",
        "transcript_evidence",
        "transcript_text",
        "prompt",
        "prompt_text",
        "system_prompt",
        "user_prompt",
        "packet",
        "bundle",
        "raw_packet",
        "request_body",
        "response_body",
        "student_name",
        "student_id",
        "email",
        "phone",
        "civil_id",
        "birth_date",
        "gender",
        "original_name",
        "filename",
    }
)


def scrub_advising_job_admin_diagnostic(diag: dict[str, Any] | None) -> dict[str, Any]:
    """Remove fields that must never appear in AdvisingAIJob.admin_diagnostic_json."""
    if not isinstance(diag, dict):
        return {}
    out: dict[str, Any] = {}
    for key, value in diag.items():
        kl = str(key).lower()
        if kl in _FORBIDDEN_ADMIN_DIAG_KEYS or "transcript" in kl or "prompt" in kl:
            continue
        if kl in ("messages", "choices", "content"):
            continue
        if isinstance(value, dict):
            nested = scrub_advising_job_admin_diagnostic(value)
            if nested:
                out[key] = nested
        elif isinstance(value, (list, tuple)):
            if kl in ("messages", "choices"):
                continue
            safe_items = []
            for item in value:
                if isinstance(item, dict):
                    nested = scrub_advising_job_admin_diagnostic(item)
                    if nested:
                        safe_items.append(nested)
                elif isinstance(item, (str, int, float, bool)) or item is None:
                    if isinstance(item, str) and len(item) > 500:
                        safe_items.append(item[:500] + "…")
                    else:
                        safe_items.append(item)
            if safe_items:
                out[key] = safe_items
        elif isinstance(value, str):
            if kl == "traceback":
                out[key] = value[:4000]
            else:
                out[key] = value[:2000] + ("…" if len(value) > 2000 else "")
        elif isinstance(value, (int, float, bool)) or value is None:
            out[key] = value
    return out


def identifier_context_for_profile(
    *,
    profile_id: int,
    student_id: str = "",
    student_name: str = "",
    parsed_summary: dict | None = None,
) -> AdvisingIdentifierContext:
    return build_identifier_context(
        profile_id=profile_id,
        student_id=student_id,
        student_name=student_name,
        parsed_summary=parsed_summary,
    )
