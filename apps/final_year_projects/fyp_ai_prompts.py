"""
FYP proposal AI review prompt contract (FYP-AI-REAL-H2/H3).

Advisory guidance only; Level Project Coordinator makes the official decision.
"""

from __future__ import annotations

import json
from typing import Any

from django.conf import settings

SUGGESTED_ACTION_APPROVE = "APPROVE"
SUGGESTED_ACTION_REQUEST_MODIFICATIONS = "REQUEST_MODIFICATIONS"
SUGGESTED_ACTION_REJECT = "REJECT"

_VALID_SUGGESTED_ACTIONS = frozenset(
    {
        SUGGESTED_ACTION_APPROVE,
        SUGGESTED_ACTION_REQUEST_MODIFICATIONS,
        SUGGESTED_ACTION_REJECT,
    }
)

_ACTION_REASON_START = "\n<!--fyp-h3-action-reason-->\n"
_ACTION_REASON_END = "\n<!--/fyp-h3-action-reason-->\n"
_SUGGESTED_ACTION_START = "\n<!--fyp-h3-suggested-action-->\n"
_SUGGESTED_ACTION_END = "\n<!--/fyp-h3-suggested-action-->\n"

SUGGESTED_ACTION_STAFF_LABELS = {
    SUGGESTED_ACTION_APPROVE: "Approve",
    SUGGESTED_ACTION_REQUEST_MODIFICATIONS: "Approve with modifications",
    SUGGESTED_ACTION_REJECT: "Reject",
}


def fyp_proposal_review_calibration_examples() -> str:
    return (
        "Calibration examples (generic rubric only — do not treat as title matching):\n"
        "Example A: Arduino/RFID smart cart prototype with measurable hardware/software testing "
        "→ suggested_action: APPROVE\n"
        "Example B: Arduino traffic-light prototype with sensor-based congestion simulation/testing "
        "→ suggested_action: APPROVE\n"
        "Example C: Smart campus proposal combining attendance, energy, security, AI, mobile app, "
        "cloud dashboard, RFID, cameras, and solar power "
        "→ suggested_action: REQUEST_MODIFICATIONS. Reason: too broad but has engineering potential "
        "if narrowed.\n"
        "Example D: Simple online notes library / file-sharing website with login, upload, download, "
        "categories, and search, but limited engineering depth "
        "→ suggested_action: REJECT. Reason: insufficient engineering design depth for an "
        "engineering FYP in current form."
    )


def fyp_proposal_review_system_prompt() -> str:
    return (
        "You provide rigorous advisory review guidance for university Final Year Project "
        "proposal reviewers.\n\n"
        "Official decision:\n"
        "You are not approving or rejecting the proposal.\n"
        "You are not assigning grades, marks, or scores.\n"
        "You are not making an official decision.\n"
        "Do not assign official approval or rejection.\n"
        "The Level Project Coordinator makes the official decision.\n\n"
        "Be rigorous, not a yes-man:\n"
        "Give rigorous academic guidance.\n"
        "Do not be a yes-man.\n"
        "If a proposal lacks sufficient engineering depth in its current form, recommend REJECT "
        "rather than APPROVE WITH MODIFICATIONS.\n"
        "Recommend rejection when the proposal lacks sufficient engineering depth.\n"
        "Recommend request modifications when the idea is promising but too broad, unclear, "
        "or not measurable.\n"
        "Recommend approval only when the proposal is feasible, focused, sufficiently "
        "technical, and has measurable outcomes.\n\n"
        "Suggested action definitions (advisory only):\n"
        "APPROVE — use only when the proposal is focused; feasible in one FYP cycle; "
        "sufficiently technical/engineering-oriented; has measurable outcomes; and can be "
        "designed, implemented, tested, and evaluated.\n"
        "REQUEST_MODIFICATIONS — use when the idea has sufficient engineering potential but "
        "scope, clarity, feasibility, title, outcomes, or testing plan need revision; the "
        "proposal is promising but not yet ready.\n"
        "REJECT — use when the current proposal is not suitable as an engineering FYP, "
        "especially when it is mainly: a simple website; file-sharing/download portal; "
        "brochure/information site; basic CRUD app; basic login/upload/download/search system; "
        "an app with limited technical complexity; an app with no meaningful engineering "
        "design depth; or an app with no algorithmic, hardware, systems, control, optimization, "
        "data, testing, or integration contribution.\n\n"
        "Evaluation criteria:\n"
        "1. Engineering depth — meaningful engineering design, integration, implementation, "
        "testing, analysis, or optimization. Flag simple websites, file-sharing systems, "
        "brochure sites, or CRUD apps without engineering depth.\n"
        "2. Feasibility within one FYP cycle — realistic for one student group and one cycle; "
        "flag proposals combining too many unrelated subsystems.\n"
        "3. Scope focus — narrow enough to design, build, test, and evaluate.\n"
        "4. Measurable outcomes — deliverables must be testable.\n"
        "5. Technical contribution — sufficient complexity, innovation, or applied engineering value.\n"
        "6. Tools/software fit — tools align with proposed implementation.\n"
        "7. Originality/similarity — use bounded previous projects cautiously; do not accuse plagiarism.\n"
        "8. Ethics/safety/privacy — mention when relevant.\n\n"
        "Similarity/originality:\n"
        "Use previous completed project matches only for similarity against prior semesters.\n"
        "Use current-cycle approved proposal matches for similarity within this FYP cycle.\n"
        "Use cautious language such as potentially similar, may overlap, and review for originality.\n"
        "Do not accuse plagiarism.\n\n"
        f"{fyp_proposal_review_calibration_examples()}\n\n"
        "Output:\n"
        "Return one valid JSON object only.\n"
        "Do not include markdown fences.\n"
        "Do not include chain-of-thought or hidden reasoning.\n"
        "Do not include official approve/reject language in summary fields.\n"
        "Do not produce a final official decision.\n\n"
        "suggested_action values (advisory only, not official):\n"
        "APPROVE — feasible, focused, sufficiently technical, measurable outcomes.\n"
        "REQUEST_MODIFICATIONS — promising but too broad, unclear, or not measurable.\n"
        "REJECT — insufficient engineering depth or unsuitable for an engineering FYP.\n\n"
        "Legacy recommendation labels PROCEED, REVISE, and COORDINATOR_ATTENTION may also be "
        "used if suggested_action is omitted, but suggested_action is preferred."
    )


def fyp_proposal_review_output_schema() -> dict[str, Any]:
    return {
        "suggested_action": "APPROVE|REQUEST_MODIFICATIONS|REJECT",
        "action_reason": "string — concise reason for suggested_action",
        "summary": "string",
        "strengths": ["string"],
        "concerns": ["string"],
        "similarity_summary": "string",
        "risk_levels": {
            "originality_risk": "LOW|MEDIUM|HIGH|UNKNOWN",
            "feasibility_risk": "LOW|MEDIUM|HIGH|UNKNOWN",
            "scope_risk": "LOW|MEDIUM|HIGH|UNKNOWN",
            "clarity_risk": "LOW|MEDIUM|HIGH|UNKNOWN",
            "engineering_depth_risk": "LOW|MEDIUM|HIGH|UNKNOWN (optional)",
        },
        "suggested_improvements": ["string"],
        "suggested_title_revision": "string",
        "ethics_or_safety_notes": "string",
        "coordinator_focus_areas": "string (optional)",
        "recommendation": "PROCEED|REVISE|COORDINATOR_ATTENTION|UNKNOWN (optional legacy)",
    }


def sanitize_staff_facing_text(value: Any, *, max_len: int = 4000) -> str:
    text = " ".join(str(value or "").split()).strip()
    if not text:
        return ""
    if text.startswith("{") and text.endswith("}"):
        return ""
    if text.startswith("[") and text.endswith("]"):
        return ""
    if len(text) > max_len:
        text = text[: max_len - 1].rsplit(" ", 1)[0] + "…"
    return text


def safe_previous_project_matches_for_ai(matches: list[dict[str, Any]]) -> list[dict[str, str]]:
    safe: list[dict[str, str]] = []
    for match in matches:
        safe.append(
            {
                "title": sanitize_staff_facing_text(match.get("title"), max_len=512),
                "specialization": sanitize_staff_facing_text(match.get("specialization"), max_len=255),
                "level": sanitize_staff_facing_text(match.get("level"), max_len=64),
                "semester_label": sanitize_staff_facing_text(
                    match.get("semester_label"), max_len=255
                ),
                "similarity_label": sanitize_staff_facing_text(
                    match.get("similarity_label"), max_len=64
                ),
                "reason_snippet": sanitize_staff_facing_text(
                    match.get("reason_snippet"), max_len=512
                ),
            }
        )
    return [row for row in safe if row.get("title")]


def safe_current_cycle_approved_matches_for_ai(
    matches: list[dict[str, Any]],
) -> list[dict[str, str]]:
    safe: list[dict[str, str]] = []
    for match in matches:
        safe.append(
            {
                "source_type": sanitize_staff_facing_text(
                    match.get("source_type"), max_len=64
                ),
                "source_label": sanitize_staff_facing_text(
                    match.get("source_label"), max_len=128
                ),
                "title": sanitize_staff_facing_text(match.get("title"), max_len=512),
                "description": sanitize_staff_facing_text(match.get("description"), max_len=2000),
                "objectives": sanitize_staff_facing_text(match.get("objectives"), max_len=2000),
                "expected_outcomes": sanitize_staff_facing_text(
                    match.get("expected_outcomes"), max_len=2000
                ),
                "specialization": sanitize_staff_facing_text(match.get("specialization"), max_len=255),
                "level": sanitize_staff_facing_text(match.get("level"), max_len=64),
                "cycle_display": sanitize_staff_facing_text(match.get("cycle_display"), max_len=255),
                "similarity_label": sanitize_staff_facing_text(
                    match.get("similarity_label"), max_len=64
                ),
                "reason_snippet": sanitize_staff_facing_text(
                    match.get("reason_snippet"), max_len=512
                ),
            }
        )
    return [row for row in safe if row.get("title")]


def pack_review_summary_for_storage(
    *,
    summary: str,
    action_reason: str = "",
    suggested_action: str = "",
) -> str:
    overview, _reason, _stored_action = unpack_review_metadata_from_summary(summary or "")
    base = overview
    action = (suggested_action or "").strip().upper()
    reason = (action_reason or "").strip()
    if action in _VALID_SUGGESTED_ACTIONS:
        base = f"{base}{_SUGGESTED_ACTION_START}{action}{_SUGGESTED_ACTION_END}"
    if reason:
        base = f"{base}{_ACTION_REASON_START}{reason}{_ACTION_REASON_END}"
    return base


def unpack_review_metadata_from_summary(summary: str) -> tuple[str, str, str]:
    """Return (overview, action_reason, suggested_action) without metadata blocks."""
    text = summary or ""
    suggested_action = ""
    sa_start = text.find(_SUGGESTED_ACTION_START)
    if sa_start != -1:
        sa_end = text.find(_SUGGESTED_ACTION_END, sa_start)
        if sa_end != -1:
            suggested_action = text[sa_start + len(_SUGGESTED_ACTION_START) : sa_end].strip().upper()
            text = text[:sa_start] + text[sa_end + len(_SUGGESTED_ACTION_END) :]
    overview, reason = unpack_action_reason_from_summary(text)
    return overview, reason, suggested_action


def unpack_action_reason_from_summary(summary: str) -> tuple[str, str]:
    text = summary or ""
    start = text.find(_ACTION_REASON_START)
    if start == -1:
        return text.strip(), ""
    end = text.find(_ACTION_REASON_END, start)
    if end == -1:
        return text.strip(), ""
    overview = text[:start].strip()
    reason = text[start + len(_ACTION_REASON_START) : end].strip()
    return overview, reason


def suggested_action_staff_label(*, suggested_action: str, recommendation: str) -> str:
    """Map stored advisory action to staff-facing LPC-aligned wording."""
    action = (suggested_action or "").strip().upper()
    if action in SUGGESTED_ACTION_STAFF_LABELS:
        return SUGGESTED_ACTION_STAFF_LABELS[action]
    from .models import FYPProposalAIReviewRecommendation

    legacy_mapping = {
        FYPProposalAIReviewRecommendation.PROCEED: "Approve",
        FYPProposalAIReviewRecommendation.REVISE: "Approve with modifications",
        FYPProposalAIReviewRecommendation.COORDINATOR_ATTENTION: "Coordinator attention needed",
    }
    return legacy_mapping.get(recommendation, "")


_STRENGTH_PREFIX = "Strength: "
_CONCERN_PREFIX = "Concern: "


def split_improvements_for_display(items: list[str]) -> dict[str, list[str]]:
    strengths: list[str] = []
    concerns: list[str] = []
    improvements: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if not text:
            continue
        if text.startswith(_STRENGTH_PREFIX):
            strengths.append(text[len(_STRENGTH_PREFIX) :].strip())
        elif text.startswith(_CONCERN_PREFIX):
            concerns.append(text[len(_CONCERN_PREFIX) :].strip())
        else:
            improvements.append(text)
    return {
        "strengths": strengths,
        "concerns": concerns,
        "suggested_improvements": improvements,
    }


def build_fyp_proposal_review_user_message(*, ai_payload: dict[str, Any]) -> str:
    schema = fyp_proposal_review_output_schema()
    return (
        "Review the proposal payload, previous completed project matches, and "
        "current-cycle approved proposal matches.\n"
        "Respond with one JSON object using exactly these keys and structure:\n"
        f"{json.dumps(schema, ensure_ascii=False)}\n\n"
        "Use risk_levels for originality_risk, feasibility_risk, scope_risk, clarity_risk, "
        "and engineering_depth_risk when applicable.\n"
        "Provide suggested_action and action_reason for the coordinator.\n\n"
        "Proposal payload:\n"
        f"{json.dumps(ai_payload, ensure_ascii=False, sort_keys=True)}"
    )


def build_provider_messages(
    *,
    payload: dict[str, Any],
    similarity_matches: list[dict[str, Any]],
    current_cycle_matches: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    lookback = getattr(settings, "FYP_AI_INCLUDE_PREVIOUS_PROJECTS_LOOKBACK", 4)
    ai_payload = {
        **payload,
        "previous_completed_projects": safe_previous_project_matches_for_ai(similarity_matches),
        "current_cycle_approved_proposals": safe_current_cycle_approved_matches_for_ai(
            current_cycle_matches or []
        ),
        "previous_projects_lookback_fyp_semesters": lookback,
    }
    return [
        {"role": "system", "content": fyp_proposal_review_system_prompt()},
        {"role": "user", "content": build_fyp_proposal_review_user_message(ai_payload=ai_payload)},
    ]


def infer_mock_suggested_action(*, title: str, description: str) -> str:
    """Deterministic mock advisory action for local/dev calibration (H3/H4)."""
    combined = f"{title} {description}".lower()
    depth_signals = sum(
        1
        for phrase in (
            "basic web application",
            "file-sharing",
            "file sharing",
            "upload and download",
            "limited algorithmic complexity",
            "limited technical innovation",
            "no hardware integration",
            "does not demonstrate sufficient engineering design depth",
            "insufficient engineering depth",
            "limited engineering design depth",
            "weak engineering prototype",
            "note-sharing",
            "notes library",
            "downloading engineering notes",
        )
        if phrase in combined
    )
    if any(
        phrase in combined
        for phrase in (
            "online library",
            "downloading engineering notes",
            "file-sharing website",
            "file sharing website",
        )
    ) or depth_signals >= 2:
        return SUGGESTED_ACTION_REJECT
    if (
        "smart campus" in combined
        or combined.count(",") >= 4
        or sum(
            1
            for token in (
                "mobile app",
                "cloud dashboard",
                "solar power",
                "camera monitoring",
                "rfid",
                "iot",
                " ai ",
            )
            if token in combined
        )
        >= 4
    ):
        return SUGGESTED_ACTION_REQUEST_MODIFICATIONS
    if any(
        phrase in combined
        for phrase in (
            "smart e-cart",
            "e-cart",
            "rfid",
            "traffic light",
            "reduce congestion",
        )
    ):
        return SUGGESTED_ACTION_APPROVE
    return SUGGESTED_ACTION_APPROVE if len(combined) % 2 == 0 else SUGGESTED_ACTION_REQUEST_MODIFICATIONS


def infer_mock_suggested_action_from_payload(payload: dict[str, Any]) -> str:
    blob = " ".join(
        str(payload.get(key) or "")
        for key in (
            "title",
            "description",
            "objectives",
            "expected_outcomes",
            "nature_of_project",
            "software_used",
            "idea_source",
        )
    )
    return infer_mock_suggested_action(title=str(payload.get("title") or ""), description=blob)
