"""
Current-cycle HoU-approved proposal similarity for AI-assisted review (H1).

Separate from FYPPreviousTitle / previous completed projects bank.
"""

from __future__ import annotations

from typing import Any

from django.db.models import QuerySet

from . import hou_package_services as hou_pkg
from .models import (
    FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
    FYPProposal,
    FYPProjectWorkspace,
)
from .proposal_status import (
    APPROVED_FOR_HOU_STATUSES,
    REJECTED_PROPOSAL_STATUSES,
    REVISION_REQUESTED_STATUSES,
)
from .title_bank_services import (
    SIMILARITY_CHECK_CHECKED_NO_MATCHES,
    SIMILARITY_CHECK_EMPTY,
    SIMILARITY_CHECK_MATCHES_FOUND,
    SIMILARITY_STATUS_BADGE_KEYS,
    SIMILARITY_STATUS_BADGE_LABELS,
    _MIN_MATCH_SCORE,
    _similarity_label,
    _tokenize,
    resolve_similarity_check_context,
    sanitize_match_title,
)

CURRENT_CYCLE_SOURCE_TYPE = "current_cycle_approved_proposal"
CURRENT_CYCLE_SOURCE_LABEL = "Current-cycle approved proposal"

_CURRENT_CYCLE_ELIGIBLE_STATUSES = frozenset(APPROVED_FOR_HOU_STATUSES) | frozenset(
    {FYPProposal.STATUS_HOU_APPROVED}
)


def _cycle_display_for_proposal(proposal: FYPProposal) -> str:
    template = proposal.assignment.template
    cycle = template.unit_cycle
    if cycle and cycle.display_name:
        return cycle.display_name
    parts = [p for p in (template.semester, template.academic_year) if (p or "").strip()]
    return " · ".join(parts)


def _workspace_status_label(proposal: FYPProposal) -> str:
    try:
        workspace = proposal.project_workspace
    except FYPProjectWorkspace.DoesNotExist:
        return ""
    return workspace.get_status_display() if workspace else ""


def _proposal_is_current_cycle_similarity_candidate(
    candidate: FYPProposal,
    *,
    subject: FYPProposal,
) -> bool:
    if candidate.pk == subject.pk:
        return False
    if candidate.slot >= FYP_ARCHIVED_PROPOSAL_SLOT_BASE:
        return False
    if candidate.status in REJECTED_PROPOSAL_STATUSES:
        return False
    if candidate.status in REVISION_REQUESTED_STATUSES:
        return False
    if candidate.status not in _CURRENT_CYCLE_ELIGIBLE_STATUSES:
        return False
    if not candidate.selected_for_hou:
        return False
    if not (candidate.title or "").strip():
        return False
    if not hou_pkg.proposal_hou_approved(candidate):
        return False
    if hou_pkg.proposal_hou_returned(candidate):
        return False
    subject_template = subject.assignment.template
    candidate_template = candidate.assignment.template
    if subject_template.unit_cycle_id != candidate_template.unit_cycle_id:
        return False
    if (subject_template.branch or "").strip() != (candidate_template.branch or "").strip():
        return False
    if (subject_template.specialization or "").strip() != (
        candidate_template.specialization or ""
    ).strip():
        return False
    if subject.assignment.level != candidate.assignment.level:
        return False
    return True


def current_cycle_approved_candidates_qs(proposal: FYPProposal) -> QuerySet[FYPProposal]:
    """Narrow queryset before per-row HoU decision checks."""
    template = proposal.assignment.template
    return (
        FYPProposal.objects.filter(
            assignment__template__unit_cycle_id=template.unit_cycle_id,
            assignment__template__branch=template.branch,
            assignment__template__specialization=template.specialization,
            assignment__level=proposal.assignment.level,
            selected_for_hou=True,
            status__in=_CURRENT_CYCLE_ELIGIBLE_STATUSES,
        )
        .exclude(pk=proposal.pk)
        .exclude(slot__gte=FYP_ARCHIVED_PROPOSAL_SLOT_BASE)
        .exclude(status__in=REJECTED_PROPOSAL_STATUSES | REVISION_REQUESTED_STATUSES)
        .select_related(
            "assignment__template",
            "assignment__template__unit_cycle",
            "project_workspace",
        )
        .prefetch_related("hou_proposal_decisions")
    )


def build_current_cycle_approved_similarity_record(candidate: FYPProposal) -> dict[str, Any]:
    template = candidate.assignment.template
    decision = hou_pkg.latest_hou_decision_for_proposal(candidate)
    hou_approved_at = ""
    if decision and decision.decided_at:
        hou_approved_at = decision.decided_at.date().isoformat()
    return {
        "source_type": CURRENT_CYCLE_SOURCE_TYPE,
        "source_label": CURRENT_CYCLE_SOURCE_LABEL,
        "proposal_id": candidate.pk,
        "title": (candidate.title or "").strip(),
        "description": (candidate.description or "").strip(),
        "objectives": (candidate.objectives or "").strip(),
        "expected_outcomes": (candidate.expected_outcomes or "").strip(),
        "specialization": template.specialization,
        "level": candidate.assignment.get_level_display()
        if candidate.assignment.level
        else candidate.assignment.level,
        "cycle_display": _cycle_display_for_proposal(candidate),
        "hou_approved_at": hou_approved_at,
        "workspace_status": _workspace_status_label(candidate),
    }


def build_current_cycle_approved_similarity_records(proposal: FYPProposal) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for candidate in current_cycle_approved_candidates_qs(proposal)[:200]:
        if _proposal_is_current_cycle_similarity_candidate(candidate, subject=proposal):
            records.append(build_current_cycle_approved_similarity_record(candidate))
    return records


def count_current_cycle_approved_candidates(proposal: FYPProposal) -> int:
    count = 0
    for candidate in current_cycle_approved_candidates_qs(proposal)[:200]:
        if _proposal_is_current_cycle_similarity_candidate(candidate, subject=proposal):
            count += 1
    return count


def _score_proposal_pair(*, subject: FYPProposal, candidate: FYPProposal) -> tuple[float, list[str]]:
    if candidate.pk == subject.pk:
        return 0.0, []
    title_tokens = _tokenize(subject.title)
    candidate_title_tokens = _tokenize(candidate.title)
    if not title_tokens or not candidate_title_tokens:
        return 0.0, []
    overlap = title_tokens & candidate_title_tokens
    title_score = len(overlap) / max(len(title_tokens), 1)
    desc_blob = " ".join(
        filter(
            None,
            [
                subject.description,
                subject.objectives,
                subject.expected_outcomes,
            ],
        )
    )
    candidate_blob = " ".join(
        filter(
            None,
            [
                candidate.description,
                candidate.objectives,
                candidate.expected_outcomes,
            ],
        )
    )
    desc_tokens = _tokenize(desc_blob)
    candidate_desc_tokens = _tokenize(candidate_blob)
    desc_overlap = (
        desc_tokens & candidate_desc_tokens if desc_tokens and candidate_desc_tokens else set()
    )
    desc_score = len(desc_overlap) / max(len(desc_tokens), 1) if desc_tokens else 0.0
    overlap |= desc_overlap

    score = title_score * 0.55 + desc_score * 0.2
    if subject.assignment.level == candidate.assignment.level:
        score += 0.12
    if (subject.assignment.template.specialization or "").strip() == (
        candidate.assignment.template.specialization or ""
    ).strip():
        score += 0.08
    if (subject.assignment.template.branch or "").strip() == (
        candidate.assignment.template.branch or ""
    ).strip():
        score += 0.02

    if not overlap and score < _MIN_MATCH_SCORE:
        return 0.0, []
    if score < _MIN_MATCH_SCORE and len(overlap) < 2:
        return 0.0, []
    return score, sorted(overlap)[:6]


def find_similar_current_cycle_approved_proposals(
    proposal: FYPProposal,
    *,
    limit: int = 5,
) -> list[dict[str, Any]]:
    scored: list[tuple[float, FYPProposal, list[str]]] = []
    for candidate in current_cycle_approved_candidates_qs(proposal)[:200]:
        if not _proposal_is_current_cycle_similarity_candidate(candidate, subject=proposal):
            continue
        score, terms = _score_proposal_pair(subject=proposal, candidate=candidate)
        if score <= 0:
            continue
        scored.append((score, candidate, terms))
    scored.sort(key=lambda row: (-row[0], row[1].title))
    results: list[dict[str, Any]] = []
    for score, candidate, terms in scored[:limit]:
        term_text = ", ".join(terms) if terms else "overlapping project terms"
        record = build_current_cycle_approved_similarity_record(candidate)
        results.append(
            {
                **record,
                "similarity_label": _similarity_label(score),
                "similarity_score": round(score, 2),
                "reason_snippet": f"Similar title terms: {term_text}",
            }
        )
    return results


def build_current_cycle_similarity_status_message(
    status: str,
    matches: list[dict[str, Any]],
    *,
    candidate_count: int = 0,
) -> str:
    if status == SIMILARITY_CHECK_EMPTY:
        return "No current-cycle approved proposals are available for comparison."
    if status == SIMILARITY_CHECK_CHECKED_NO_MATCHES:
        return "No similar current-cycle approved proposals found."
    message = "Potential similarity with current-cycle approved proposal."
    if matches:
        top = matches[0]
        title = sanitize_match_title(top.get("title"))
        if title:
            message = f"{message} (Closest: '{title}')"
    return message


def resolve_current_cycle_similarity_check_context(
    proposal: FYPProposal,
    matches: list[dict[str, Any]],
    *,
    candidate_count: int | None = None,
) -> dict[str, Any]:
    if candidate_count is None:
        candidate_count = count_current_cycle_approved_candidates(proposal)
    if matches:
        status = SIMILARITY_CHECK_MATCHES_FOUND
    elif candidate_count == 0:
        status = SIMILARITY_CHECK_EMPTY
    else:
        status = SIMILARITY_CHECK_CHECKED_NO_MATCHES
    message = build_current_cycle_similarity_status_message(
        status,
        matches,
        candidate_count=candidate_count,
    )
    return {
        "key": "current_cycle_approved",
        "label": "Current-cycle approved proposals",
        "status": status,
        "message": message,
        "candidate_count": candidate_count,
        "match_count": len(matches),
        "badge_label": _current_cycle_badge_label(status, matches),
        "badge_key": _current_cycle_badge_key(status, matches),
        "matches": matches,
    }


def _current_cycle_badge_label(status: str, matches: list[dict[str, Any]]) -> str:
    if matches:
        return "Potential similarity with current-cycle approved proposal"
    if status == SIMILARITY_CHECK_EMPTY:
        return "No current-cycle approved proposals"
    if status == SIMILARITY_CHECK_CHECKED_NO_MATCHES:
        return "Checked — no close matches"
    return SIMILARITY_STATUS_BADGE_LABELS.get(status, "")


def _current_cycle_badge_key(status: str, matches: list[dict[str, Any]]) -> str:
    if matches:
        return SIMILARITY_STATUS_BADGE_KEYS.get(SIMILARITY_CHECK_MATCHES_FOUND, "blocked")
    return SIMILARITY_STATUS_BADGE_KEYS.get(status, "neutral")


def _previous_source_label() -> str:
    return "Previous completed projects"


def build_multi_source_similarity_summary(
    proposal: FYPProposal,
    *,
    previous_matches: list[dict[str, Any]],
    current_cycle_matches: list[dict[str, Any]],
    lookback: int | None = None,
) -> str:
    from django.conf import settings

    if lookback is None:
        lookback = int(getattr(settings, "FYP_AI_INCLUDE_PREVIOUS_PROJECTS_LOOKBACK", 4))
    previous_ctx = resolve_similarity_check_context(proposal, previous_matches, lookback=lookback)
    current_ctx = resolve_current_cycle_similarity_check_context(
        proposal,
        current_cycle_matches,
    )
    return (
        f"{_previous_source_label()}:\n{previous_ctx['message']}\n\n"
        f"{current_ctx['label']}:\n{current_ctx['message']}"
    )


def resolve_multi_source_similarity_check_context(
    proposal: FYPProposal,
    *,
    previous_matches: list[dict[str, Any]],
    current_cycle_matches: list[dict[str, Any]],
    lookback: int | None = None,
) -> dict[str, Any]:
    from django.conf import settings

    if lookback is None:
        lookback = int(getattr(settings, "FYP_AI_INCLUDE_PREVIOUS_PROJECTS_LOOKBACK", 4))
    previous_ctx = resolve_similarity_check_context(proposal, previous_matches, lookback=lookback)
    current_ctx = resolve_current_cycle_similarity_check_context(
        proposal,
        current_cycle_matches,
    )
    previous_source = {
        "key": "previous_completed",
        "label": _previous_source_label(),
        "status": previous_ctx["status"],
        "message": previous_ctx["message"],
        "candidate_count": previous_ctx["bank_candidate_count"],
        "match_count": previous_ctx["match_count"],
        "badge_label": previous_ctx["badge_label"],
        "badge_key": previous_ctx["badge_key"],
        "matches": previous_matches,
    }
    sources = [previous_source, current_ctx]
    has_any_match = bool(previous_matches or current_cycle_matches)
    if has_any_match:
        overall_status = SIMILARITY_CHECK_MATCHES_FOUND
        overall_badge_label = "Potential matches found"
        overall_badge_key = SIMILARITY_STATUS_BADGE_KEYS[SIMILARITY_CHECK_MATCHES_FOUND]
    elif previous_ctx["status"] == SIMILARITY_CHECK_EMPTY and current_ctx["status"] == SIMILARITY_CHECK_EMPTY:
        overall_status = SIMILARITY_CHECK_EMPTY
        overall_badge_label = "No similarity sources available"
        overall_badge_key = "neutral"
    else:
        overall_status = SIMILARITY_CHECK_CHECKED_NO_MATCHES
        overall_badge_label = "Checked — no close matches"
        overall_badge_key = SIMILARITY_STATUS_BADGE_KEYS[SIMILARITY_CHECK_CHECKED_NO_MATCHES]
    message = build_multi_source_similarity_summary(
        proposal,
        previous_matches=previous_matches,
        current_cycle_matches=current_cycle_matches,
        lookback=lookback,
    )
    return {
        "sources": sources,
        "status": overall_status,
        "message": message,
        "badge_label": overall_badge_label,
        "badge_key": overall_badge_key,
        "has_any_match": has_any_match,
        "lookback": lookback,
    }


def current_cycle_similarity_improvement_notes(matches: list[dict[str, Any]]) -> list[str]:
    notes: list[str] = []
    for match in matches[:3]:
        label = match.get("similarity_label", "possible overlap").lower()
        title = match.get("title") or "approved proposal"
        notes.append(
            "Potentially similar current-cycle approved proposal "
            f"({label}): {title}. "
            f"{match.get('reason_snippet', '')} Already approved in this FYP cycle."
        )
    return notes
