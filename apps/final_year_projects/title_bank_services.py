"""
Previous completed FYP projects bank — backfill and deterministic similarity (C5D).

No embeddings, vector DB, or external AI. Advisory similarity wording only.
"""

from __future__ import annotations

import re
from typing import Any

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import Q, QuerySet

from apps.accounts.role_resolution import user_effective_role_in

from . import permissions as perm
from .audit import log_fyp
from .models import (
    FYPPreviousTitle,
    FYPPreviousTitleSourceType,
    FYPProposal,
    FYPTemplate,
    FYPUnitCycle,
)
from .org import specializations_equivalent, units_equivalent
from .proposal_status import APPROVED_FOR_HOU_STATUSES
from .term_resolution import (
    get_recent_fyp_semester_window,
    is_summer_fyp_term,
    resolve_academic_term_row_for_fyp_term,
    resolve_current_academic_term_row,
    semester_numbers_in_recent_fyp_window,
)
from .workspace_eligibility import proposal_is_workspace_ready

DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK = 4
PREVIOUS_COMPLETED_FYP_PROJECTS_PAGE_TITLE = "Previous Completed FYP Projects"

SIMILARITY_CHECK_EMPTY = "EMPTY"
SIMILARITY_CHECK_CHECKED_NO_MATCHES = "CHECKED_NO_MATCHES"
SIMILARITY_CHECK_MATCHES_FOUND = "MATCHES_FOUND"

SIMILARITY_STATUS_BADGE_LABELS = {
    SIMILARITY_CHECK_EMPTY: "Bank empty",
    SIMILARITY_CHECK_CHECKED_NO_MATCHES: "Checked — no close matches",
    SIMILARITY_CHECK_MATCHES_FOUND: "Potential matches found",
}

SIMILARITY_STATUS_BADGE_KEYS = {
    SIMILARITY_CHECK_EMPTY: "neutral",
    SIMILARITY_CHECK_CHECKED_NO_MATCHES: "doing",
    SIMILARITY_CHECK_MATCHES_FOUND: "blocked",
}

_TITLE_TOKEN_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "for",
        "of",
        "and",
        "to",
        "in",
        "on",
        "with",
        "using",
        "based",
        "system",
        "project",
        "fyp",
    }
)

_MIN_MATCH_SCORE = 0.28


def normalize_project_title(title: str) -> str:
    """Lowercase, strip punctuation noise, collapse whitespace."""
    raw = (title or "").strip().lower()
    if not raw:
        return ""
    cleaned = re.sub(r"[^\w\s]", " ", raw, flags=re.UNICODE)
    return " ".join(cleaned.split())


def _supervisor_display_name(user) -> str:
    if not user:
        return ""
    profile = getattr(user, "staff_profile", None)
    if profile and profile.name:
        return profile.name
    return user.get_full_name() or getattr(user, "username", "") or ""


def _semester_label_for_proposal(proposal: FYPProposal) -> str:
    template = proposal.assignment.template
    cycle = template.unit_cycle
    if cycle and cycle.display_name:
        return cycle.display_name
    parts = [p for p in (template.semester, template.academic_year) if (p or "").strip()]
    return " · ".join(parts)


def _resolve_term_row_for_proposal(proposal: FYPProposal):
    template = proposal.assignment.template
    cycle = template.unit_cycle
    semester = (cycle.semester if cycle else template.semester) or ""
    academic_year = (cycle.academic_year if cycle else template.academic_year) or ""
    return resolve_academic_term_row_for_fyp_term(
        semester=semester,
        academic_year=academic_year,
    )


def proposal_is_summer_fyp(proposal: FYPProposal) -> bool:
    template = proposal.assignment.template
    cycle = template.unit_cycle
    semester = (cycle.semester if cycle else template.semester) or ""
    academic_year = (cycle.academic_year if cycle else template.academic_year) or ""
    return is_summer_fyp_term(semester=semester, academic_year=academic_year)


def proposal_is_eligible_for_title_bank(proposal: FYPProposal) -> bool:
    template = proposal.assignment.template
    if not template or not template.unit_cycle_id:
        return False
    if proposal_is_summer_fyp(proposal):
        return False
    if not (proposal.title or "").strip():
        return False
    return proposal_is_workspace_ready(proposal=proposal, template=template)


def _eligibility_skip_reason(proposal: FYPProposal) -> str | None:
    from . import hou_package_services as hou_pkg

    template = proposal.assignment.template
    if not template or not template.unit_cycle_id:
        return "invalid_template"
    if proposal_is_summer_fyp(proposal):
        return "summer"
    if not (proposal.title or "").strip():
        return "blank_title"
    if not hou_pkg.proposal_hou_approved(proposal):
        return "not_hou_approved"
    if proposal.status not in APPROVED_FOR_HOU_STATUSES:
        return "status"
    if not proposal.selected_for_hou:
        return "not_selected"
    if not proposal.students.exists():
        return "no_students"
    return None


def build_title_bank_entry_from_proposal(proposal: FYPProposal) -> dict[str, Any]:
    assignment = proposal.assignment
    template = assignment.template
    cycle = template.unit_cycle
    title = (proposal.title or "").strip()
    term_row = _resolve_term_row_for_proposal(proposal)
    student_count = proposal.students.count()
    return {
        "title": title,
        "normalized_title": normalize_project_title(title),
        "abstract_or_description": (proposal.description or "").strip(),
        "objectives": (proposal.objectives or "").strip(),
        "expected_outcomes": (proposal.expected_outcomes or "").strip(),
        "nature_of_project": (proposal.nature_of_project or "").strip()[:255],
        "software_used": (proposal.software_used or "").strip()[:255],
        "idea_source": (proposal.idea_source or "").strip()[:255],
        "specialization": template.specialization,
        "level": assignment.level,
        "unit": template.unit,
        "branch": template.branch,
        "academic_year": template.academic_year,
        "semester": template.semester,
        "semester_label": _semester_label_for_proposal(proposal),
        "semester_number": term_row.semester_number if term_row else None,
        "supervisor_name": _supervisor_display_name(assignment.supervisor),
        "student_count": student_count,
        "source_type": FYPPreviousTitleSourceType.PROPOSAL,
        "source_proposal": proposal,
        "source_cycle": cycle,
        "source_template": template,
        "is_active": True,
    }


def _eligible_proposals_qs(
    *,
    cycle: FYPUnitCycle | None = None,
    template: FYPTemplate | None = None,
):
    qs = (
        FYPProposal.objects.filter(status__in=APPROVED_FOR_HOU_STATUSES, selected_for_hou=True)
        .exclude(title="")
        .select_related(
            "assignment__supervisor",
            "assignment__supervisor__staff_profile",
            "assignment__template",
            "assignment__template__unit_cycle",
        )
        .prefetch_related("students")
    )
    if template is not None:
        qs = qs.filter(assignment__template=template)
    elif cycle is not None:
        qs = qs.filter(assignment__template__unit_cycle=cycle)
    return qs


def _reference_term_row_for_sync(
    *,
    cycle: FYPUnitCycle | None = None,
    template: FYPTemplate | None = None,
):
    if cycle is not None:
        return resolve_academic_term_row_for_fyp_term(
            semester=cycle.semester,
            academic_year=cycle.academic_year,
        )
    if template is not None:
        cycle = template.unit_cycle
        if cycle:
            return resolve_academic_term_row_for_fyp_term(
                semester=cycle.semester,
                academic_year=cycle.academic_year,
            )
        return resolve_academic_term_row_for_fyp_term(
            semester=template.semester,
            academic_year=template.academic_year,
        )
    row, _source = resolve_current_academic_term_row()
    return row


def _proposal_in_lookback_window(
    proposal: FYPProposal,
    *,
    allowed_semester_numbers: frozenset[int] | None,
) -> bool:
    if allowed_semester_numbers is None:
        return True
    term_row = _resolve_term_row_for_proposal(proposal)
    if not term_row:
        return False
    return term_row.semester_number in allowed_semester_numbers


def sync_previous_titles_from_approved_proposals(
    *,
    user=None,
    cycle: FYPUnitCycle | None = None,
    template: FYPTemplate | None = None,
    all_history: bool = False,
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
) -> dict[str, int]:
    """
    Idempotent backfill from workspace-ready completed FYP projects.
    Returns operational counts for created/updated/skipped/excluded buckets.
    """
    created = 0
    updated = 0
    skipped = 0
    excluded_no_students = 0
    excluded_not_hou_approved = 0
    excluded_summer = 0
    excluded_outside_lookback = 0
    deactivated = 0

    reference_row = _reference_term_row_for_sync(cycle=cycle, template=template)
    allowed_semester_numbers = None
    if not all_history:
        allowed_semester_numbers = semester_numbers_in_recent_fyp_window(
            reference_row,
            count=lookback,
        )

    scope_qs = _eligible_proposals_qs(cycle=cycle, template=template)
    seen_proposal_ids: set[int] = set()

    for proposal in scope_qs:
        seen_proposal_ids.add(proposal.pk)
        reason = _eligibility_skip_reason(proposal)
        if reason == "no_students":
            excluded_no_students += 1
        elif reason == "not_hou_approved":
            excluded_not_hou_approved += 1
        elif reason == "summer":
            excluded_summer += 1
        if reason:
            existing = FYPPreviousTitle.objects.filter(
                source_proposal=proposal,
                is_active=True,
            ).first()
            if existing is not None:
                existing.is_active = False
                existing.save(update_fields=["is_active", "updated_at"])
                deactivated += 1
            continue
        if not _proposal_in_lookback_window(
            proposal,
            allowed_semester_numbers=allowed_semester_numbers,
        ):
            excluded_outside_lookback += 1
            continue
        payload = build_title_bank_entry_from_proposal(proposal)
        existing = FYPPreviousTitle.objects.filter(source_proposal=proposal, is_active=True).first()
        if existing is None:
            inactive = FYPPreviousTitle.objects.filter(source_proposal=proposal, is_active=False).first()
            if inactive is not None:
                for field, value in payload.items():
                    if field != "created_by":
                        setattr(inactive, field, value)
                inactive.is_active = True
                inactive.save()
                updated += 1
                continue
            FYPPreviousTitle.objects.create(**payload, created_by=user)
            created += 1
            continue
        changed = False
        for field, value in payload.items():
            if field in ("source_proposal", "created_by"):
                continue
            if getattr(existing, field) != value:
                setattr(existing, field, value)
                changed = True
        if changed:
            existing.save()
            updated += 1
        else:
            skipped += 1

    if cycle is not None or template is not None:
        stale_qs = FYPPreviousTitle.objects.filter(is_active=True, source_proposal__isnull=False)
        if template is not None:
            stale_qs = stale_qs.filter(source_template=template)
        elif cycle is not None:
            stale_qs = stale_qs.filter(source_cycle=cycle)
        for entry in stale_qs.select_related("source_proposal"):
            if entry.source_proposal_id not in seen_proposal_ids:
                entry.is_active = False
                entry.save(update_fields=["is_active", "updated_at"])
                deactivated += 1

    counts = {
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "excluded_no_students": excluded_no_students,
        "excluded_not_hou_approved": excluded_not_hou_approved,
        "excluded_summer": excluded_summer,
        "excluded_outside_lookback": excluded_outside_lookback,
        "deactivated": deactivated,
    }
    if user is not None and (created or updated or deactivated):
        log_fyp(
            user,
            "FYP_PREVIOUS_TITLES_BANK_SYNCED",
            "FYPPreviousTitleBankSync",
            cycle.pk if cycle else (template.pk if template else 0),
            after=counts,
        )
    return counts


def _lookback_semester_numbers_for_proposal(
    proposal: FYPProposal,
    *,
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
) -> frozenset[int]:
    reference_row = _resolve_term_row_for_proposal(proposal)
    return semester_numbers_in_recent_fyp_window(reference_row, count=lookback)


def _tokenize(text: str) -> set[str]:
    norm = normalize_project_title(text)
    if not norm:
        return set()
    return {
        token
        for token in norm.split()
        if len(token) > 2 and token not in _TITLE_TOKEN_STOPWORDS
    }


def _similarity_label(score: float) -> str:
    if score >= 0.62:
        return "Strong similarity"
    if score >= 0.38:
        return "Moderate similarity"
    return "Possible overlap"


def _score_bank_entry(*, proposal: FYPProposal, entry: FYPPreviousTitle) -> tuple[float, list[str]]:
    if entry.source_proposal_id == proposal.pk:
        return 0.0, []
    prop_template = proposal.assignment.template
    title_tokens = _tokenize(proposal.title)
    bank_title_tokens = _tokenize(entry.title)
    if not title_tokens or not bank_title_tokens:
        return 0.0, []
    overlap = title_tokens & bank_title_tokens
    title_score = len(overlap) / max(len(title_tokens), 1)
    desc_blob = " ".join(
        filter(
            None,
            [
                proposal.description,
                proposal.objectives,
                proposal.expected_outcomes,
            ],
        )
    )
    bank_blob = " ".join(
        filter(
            None,
            [
                entry.abstract_or_description,
                entry.objectives,
                entry.expected_outcomes,
            ],
        )
    )
    desc_tokens = _tokenize(desc_blob)
    bank_desc_tokens = _tokenize(bank_blob)
    desc_overlap = desc_tokens & bank_desc_tokens if desc_tokens and bank_desc_tokens else set()
    desc_score = len(desc_overlap) / max(len(desc_tokens), 1) if desc_tokens else 0.0
    overlap |= desc_overlap

    score = title_score * 0.55 + desc_score * 0.2
    if proposal.assignment.level == entry.level:
        score += 0.12
    if specializations_equivalent(prop_template.specialization, entry.specialization):
        score += 0.08
    if units_equivalent(prop_template.unit, entry.unit):
        score += 0.03
    if (prop_template.branch or "").strip() == (entry.branch or "").strip():
        score += 0.02

    if not overlap and score < _MIN_MATCH_SCORE:
        return 0.0, []
    if score < _MIN_MATCH_SCORE and len(overlap) < 2:
        return 0.0, []
    reason_terms = sorted(overlap)[:6]
    return score, reason_terms


def _bank_candidates_qs_for_proposal(
    proposal: FYPProposal,
    *,
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
):
    """Active bank rows considered before similarity scoring (same hard filters as matching)."""
    template = proposal.assignment.template
    branch = (template.branch or "").strip()
    allowed_numbers = _lookback_semester_numbers_for_proposal(proposal, lookback=lookback)
    qs = FYPPreviousTitle.objects.filter(is_active=True, student_count__gt=0).exclude(
        source_proposal=proposal
    )
    if branch:
        qs = qs.filter(branch=branch)
    if allowed_numbers:
        qs = qs.filter(semester_number__in=allowed_numbers)
    return qs


def count_bank_candidates_for_proposal(
    proposal: FYPProposal,
    *,
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
) -> int:
    return _bank_candidates_qs_for_proposal(proposal, lookback=lookback).count()


def build_similarity_check_status(
    proposal: FYPProposal,
    matches: list[dict[str, Any]],
    *,
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
    bank_candidate_count: int | None = None,
) -> str:
    if matches:
        return SIMILARITY_CHECK_MATCHES_FOUND
    if bank_candidate_count is None:
        bank_candidate_count = count_bank_candidates_for_proposal(proposal, lookback=lookback)
    if bank_candidate_count == 0:
        return SIMILARITY_CHECK_EMPTY
    return SIMILARITY_CHECK_CHECKED_NO_MATCHES


def build_similarity_status_message(
    status: str,
    matches: list[dict[str, Any]],
    *,
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
) -> str:
    if status == SIMILARITY_CHECK_EMPTY:
        return "No previous completed project records are available for comparison."
    if status == SIMILARITY_CHECK_CHECKED_NO_MATCHES:
        return (
            f"The previous completed projects bank was checked for the last {lookback} FYP "
            "semesters. No close matches were found."
        )
    message = (
        "Potentially similar previous completed projects were found. Review for originality."
    )
    if matches:
        top = matches[0]
        title = sanitize_match_title(top.get("title"))
        if title:
            message = f"{message} (Closest: '{title}')"
    return message


def sanitize_match_title(value: Any) -> str:
    text = " ".join(str(value or "").split()).strip()
    if len(text) > 120:
        text = text[:117].rsplit(" ", 1)[0] + "…"
    return text


def resolve_similarity_check_context(
    proposal: FYPProposal,
    matches: list[dict[str, Any]],
    *,
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
) -> dict[str, Any]:
    bank_candidate_count = count_bank_candidates_for_proposal(proposal, lookback=lookback)
    status = build_similarity_check_status(
        proposal,
        matches,
        lookback=lookback,
        bank_candidate_count=bank_candidate_count,
    )
    message = build_similarity_status_message(status, matches, lookback=lookback)
    return {
        "status": status,
        "message": message,
        "bank_candidate_count": bank_candidate_count,
        "match_count": len(matches),
        "badge_label": SIMILARITY_STATUS_BADGE_LABELS.get(status, ""),
        "badge_key": SIMILARITY_STATUS_BADGE_KEYS.get(status, "neutral"),
        "lookback": lookback,
    }


def find_similar_previous_titles(
    proposal: FYPProposal,
    limit: int = 5,
    *,
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
) -> list[dict[str, Any]]:
    """Deterministic advisory matches from active completed projects in the lookback window."""
    candidates = list(_bank_candidates_qs_for_proposal(proposal, lookback=lookback)[:500])
    scored: list[tuple[float, FYPPreviousTitle, list[str]]] = []
    for entry in candidates:
        score, terms = _score_bank_entry(proposal=proposal, entry=entry)
        if score <= 0:
            continue
        scored.append((score, entry, terms))
    scored.sort(key=lambda row: (-row[0], row[1].title))
    results: list[dict[str, Any]] = []
    for score, entry, terms in scored[:limit]:
        term_text = ", ".join(terms) if terms else "overlapping project terms"
        results.append(
            {
                "title": entry.title,
                "similarity_label": _similarity_label(score),
                "similarity_score": round(score, 2),
                "specialization": entry.specialization,
                "level": entry.get_level_display() if entry.level else entry.level,
                "semester_label": entry.semester_label or entry.semester,
                "supervisor_name": entry.supervisor_name,
                "reason_snippet": f"Similar title terms: {term_text}",
            }
        )
    return results


def build_similarity_summary_for_proposal(
    proposal: FYPProposal,
    matches: list[dict[str, Any]],
    *,
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
) -> str:
    ctx = resolve_similarity_check_context(proposal, matches, lookback=lookback)
    return ctx["message"]


def similarity_improvement_notes(matches: list[dict[str, Any]]) -> list[str]:
    notes: list[str] = []
    for match in matches[:3]:
        notes.append(
            "Potentially similar completed project "
            f"({match['similarity_label'].lower()}): {match['title']}. "
            f"{match['reason_snippet']}. Review for originality."
        )
    return notes


def _filter_bank_qs_for_report(
    qs: QuerySet[FYPPreviousTitle],
    *,
    branch: str = "",
    unit: str = "",
    specialization: str = "",
) -> QuerySet[FYPPreviousTitle]:
    if branch.strip():
        qs = qs.filter(branch__iexact=branch.strip())
    if unit.strip():
        qs = qs.filter(unit__icontains=unit.strip())
    if specialization.strip():
        qs = qs.filter(specialization__icontains=specialization.strip())
    return qs


def _classify_bank_entry_for_proposal(
    proposal: FYPProposal,
    entry: FYPPreviousTitle,
    *,
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
    allowed_numbers: frozenset[int],
) -> str:
    if not entry.is_active:
        return "inactive"
    if entry.student_count <= 0:
        return "no_students"
    if entry.source_proposal_id == proposal.pk:
        return "same_source_proposal"
    prop_branch = (proposal.assignment.template.branch or "").strip()
    if prop_branch and (entry.branch or "").strip() != prop_branch:
        return "branch_mismatch"
    if allowed_numbers and entry.semester_number not in allowed_numbers:
        return "outside_lookback"
    if "summer" in (entry.semester or "").lower():
        return "summer_term"
    score, _terms = _score_bank_entry(proposal=proposal, entry=entry)
    if score <= 0:
        return "below_threshold"
    return "matched"


def count_sync_eligible_proposals(
    *,
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
    all_history: bool = False,
) -> int:
    reference_row, _source = resolve_current_academic_term_row()
    allowed_semester_numbers = None
    if not all_history:
        allowed_semester_numbers = semester_numbers_in_recent_fyp_window(
            reference_row,
            count=lookback,
        )
    count = 0
    for proposal in _eligible_proposals_qs():
        if _eligibility_skip_reason(proposal):
            continue
        if not _proposal_in_lookback_window(
            proposal,
            allowed_semester_numbers=allowed_semester_numbers,
        ):
            continue
        count += 1
    return count


def build_previous_titles_diagnostic_report(
    *,
    proposal: FYPProposal | None = None,
    branch: str = "",
    unit: str = "",
    specialization: str = "",
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
    include_staff_names: bool = False,
) -> dict[str, Any]:
    """Operational report for bank coverage and optional proposal similarity diagnostics."""
    from django.db.models import Count

    base_qs = FYPPreviousTitle.objects.all()
    scoped_qs = _filter_bank_qs_for_report(
        base_qs,
        branch=branch,
        unit=unit,
        specialization=specialization,
    )
    active_qs = scoped_qs.filter(is_active=True)
    reference_row, _source = resolve_current_academic_term_row()
    window = get_recent_fyp_semester_window(reference_row, count=lookback)
    window_labels = [row.term_label for row in window]

    report: dict[str, Any] = {
        "total_active_bank_records": active_qs.count(),
        "total_bank_records": scoped_qs.count(),
        "by_branch": list(active_qs.values("branch").annotate(c=Count("id")).order_by("-c")),
        "by_unit": list(active_qs.values("unit").annotate(c=Count("id")).order_by("-c")[:20]),
        "by_specialization": list(
            active_qs.values("specialization").annotate(c=Count("id")).order_by("-c")[:20]
        ),
        "by_level": list(active_qs.values("level").annotate(c=Count("id")).order_by("-c")),
        "lookback": lookback,
        "lookback_labels": window_labels,
        "sync_eligible_proposals": count_sync_eligible_proposals(
            lookback=lookback,
            all_history=False,
        ),
        "proposal": None,
    }

    if proposal is None:
        return report

    matches = find_similar_previous_titles(proposal, lookback=lookback)
    sim_ctx = resolve_similarity_check_context(proposal, matches, lookback=lookback)
    allowed_numbers = _lookback_semester_numbers_for_proposal(proposal, lookback=lookback)
    candidate_count = count_bank_candidates_for_proposal(proposal, lookback=lookback)

    exclusions: dict[str, int] = {
        "inactive": 0,
        "no_students": 0,
        "same_source_proposal": 0,
        "branch_mismatch": 0,
        "outside_lookback": 0,
        "summer_term": 0,
        "below_threshold": 0,
        "matched": 0,
    }
    for entry in scoped_qs.filter(is_active=True)[:2000]:
        reason = _classify_bank_entry_for_proposal(
            proposal,
            entry,
            lookback=lookback,
            allowed_numbers=allowed_numbers,
        )
        exclusions[reason] = exclusions.get(reason, 0) + 1

    top_matches = []
    for match in matches[:5]:
        row = {
            "title": match.get("title"),
            "similarity_score": match.get("similarity_score"),
            "similarity_label": match.get("similarity_label"),
            "reason_snippet": match.get("reason_snippet"),
        }
        if include_staff_names:
            row["supervisor_name"] = match.get("supervisor_name") or ""
        top_matches.append(row)

    report["proposal"] = {
        "id": proposal.pk,
        "title": (proposal.title or "").strip(),
        "branch": proposal.assignment.template.branch,
        "unit": proposal.assignment.template.unit,
        "specialization": proposal.assignment.template.specialization,
        "candidate_count": candidate_count,
        "match_count": len(matches),
        "similarity_status": sim_ctx["status"],
        "similarity_message": sim_ctx["message"],
        "top_matches": top_matches,
        "exclusions": exclusions,
    }
    return report


def format_previous_titles_diagnostic_report(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("Previous completed FYP projects bank report")
    lines.append(f"Total active bank records: {report['total_active_bank_records']}")
    lines.append(f"Total bank records (scoped): {report['total_bank_records']}")
    lines.append(f"Lookback window ({report['lookback']} FYP semesters): {', '.join(report['lookback_labels']) or '—'}")
    lines.append(f"Sync-eligible proposals (default lookback): {report['sync_eligible_proposals']}")

    if report["by_branch"]:
        lines.append("By branch:")
        for row in report["by_branch"]:
            lines.append(f"  - {row['branch'] or '—'}: {row['c']}")
    if report["by_unit"]:
        lines.append("By unit:")
        for row in report["by_unit"]:
            lines.append(f"  - {row['unit'] or '—'}: {row['c']}")
    if report["by_specialization"]:
        lines.append("By specialization:")
        for row in report["by_specialization"]:
            lines.append(f"  - {row['specialization'] or '—'}: {row['c']}")
    if report["by_level"]:
        lines.append("By level:")
        for row in report["by_level"]:
            lines.append(f"  - {row['level'] or '—'}: {row['c']}")

    proposal_report = report.get("proposal")
    if proposal_report:
        lines.append("")
        lines.append(f"Proposal #{proposal_report['id']}: {proposal_report['title']}")
        lines.append(
            f"Scope: {proposal_report['branch']} · {proposal_report['unit']} · "
            f"{proposal_report['specialization']}"
        )
        lines.append(f"Similarity status: {proposal_report['similarity_status']}")
        lines.append(f"Candidates after filters: {proposal_report['candidate_count']}")
        lines.append(f"Matches above threshold: {proposal_report['match_count']}")
        lines.append(f"Message: {proposal_report['similarity_message']}")
        if proposal_report["top_matches"]:
            lines.append("Top matches:")
            for match in proposal_report["top_matches"]:
                lines.append(
                    f"  - {match['title']} "
                    f"(score={match.get('similarity_score')}, "
                    f"{match.get('similarity_label')}) "
                    f"{match.get('reason_snippet')}"
                )
        exclusions = proposal_report.get("exclusions") or {}
        if exclusions:
            lines.append("Exclusion summary (active scoped records):")
            for key, count in sorted(exclusions.items()):
                if count:
                    lines.append(f"  - {key}: {count}")
    return "\n".join(lines)


def _entry_visible_to_user(user: AbstractBaseUser, entry: FYPPreviousTitle) -> bool:
    return perm.previous_completed_project_entry_visible(
        user,
        unit=entry.unit,
        branch=entry.branch,
        specialization=entry.specialization,
        level=entry.level,
    )


def browsable_previous_titles_qs(
    user: AbstractBaseUser,
    *,
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
    reference_row=None,
    all_history: bool = False,
) -> QuerySet[FYPPreviousTitle]:
    if not perm.user_may_browse_previous_completed_fyp_projects(user):
        return FYPPreviousTitle.objects.none()
    qs = (
        FYPPreviousTitle.objects.filter(is_active=True, student_count__gt=0)
        .exclude(semester__icontains="summer")
        .select_related("source_cycle", "source_template")
        .order_by("-semester_number", "-academic_year", "title")
    )
    if not all_history:
        if reference_row is None:
            reference_row, _source = resolve_current_academic_term_row()
        allowed = semester_numbers_in_recent_fyp_window(reference_row, count=lookback)
        if allowed:
            qs = qs.filter(semester_number__in=allowed)
        else:
            return FYPPreviousTitle.objects.none()
    profile = perm._profile(user)
    if not user.is_superuser and not user_effective_role_in(user, "VC"):
        branch = perm.profile_branch_value(profile)
        if not branch:
            return FYPPreviousTitle.objects.none()
        qs = qs.filter(branch=branch)
    visible_ids = [entry.pk for entry in qs[:2000] if _entry_visible_to_user(user, entry)]
    return FYPPreviousTitle.objects.filter(pk__in=visible_ids).order_by(
        "-semester_number",
        "-academic_year",
        "title",
    )


def filter_previous_titles_for_browse(
    qs: QuerySet[FYPPreviousTitle],
    *,
    academic_year: str = "",
    semester: str = "",
    specialization: str = "",
    level: str = "",
    supervisor: str = "",
    keyword: str = "",
) -> QuerySet[FYPPreviousTitle]:
    if academic_year.strip():
        qs = qs.filter(academic_year__iexact=academic_year.strip())
    if semester.strip():
        qs = qs.filter(semester__iexact=semester.strip())
    if specialization.strip():
        qs = qs.filter(specialization__icontains=specialization.strip())
    if level.strip():
        qs = qs.filter(level=level.strip())
    if supervisor.strip():
        qs = qs.filter(supervisor_name__icontains=supervisor.strip())
    if keyword.strip():
        term = keyword.strip()
        qs = qs.filter(
            Q(title__icontains=term)
            | Q(abstract_or_description__icontains=term)
            | Q(objectives__icontains=term)
        )
    return qs


def build_previous_completed_projects_page_context(
    user: AbstractBaseUser,
    *,
    filters: dict[str, str] | None = None,
    lookback: int = DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
    all_history: bool = False,
) -> dict[str, Any]:
    filters = filters or {}
    reference_row, _source = resolve_current_academic_term_row()
    base_qs = browsable_previous_titles_qs(
        user,
        lookback=lookback,
        reference_row=reference_row,
        all_history=all_history,
    )
    rows = list(
        filter_previous_titles_for_browse(
            base_qs,
            academic_year=filters.get("academic_year", ""),
            semester=filters.get("semester", ""),
            specialization=filters.get("specialization", ""),
            level=filters.get("level", ""),
            supervisor=filters.get("supervisor", ""),
            keyword=filters.get("keyword", ""),
        )[:500]
    )
    window = get_recent_fyp_semester_window(reference_row, count=lookback)
    window_labels = [row.term_label for row in window]
    grouped_sections = _group_previous_title_rows(rows)
    return {
        "page_title": PREVIOUS_COMPLETED_FYP_PROJECTS_PAGE_TITLE,
        "rows": rows,
        "grouped_sections": grouped_sections,
        "filters": filters,
        "lookback": lookback,
        "lookback_labels": window_labels,
        "read_only": perm.user_may_browse_previous_completed_fyp_projects_read_only(user),
        "result_count": len(rows),
    }


def _group_previous_title_rows(rows) -> list[dict]:
    """Display grouping by specialization, then semester/cycle — no new persistence."""
    from collections import OrderedDict

    by_spec: OrderedDict[str, OrderedDict[tuple[str, str], list]] = OrderedDict()
    for row in rows:
        spec = (row.specialization or "Unspecified").strip()
        term_key = (
            (row.academic_year or "").strip(),
            (row.semester or "").strip(),
        )
        by_spec.setdefault(spec, OrderedDict())
        by_spec[spec].setdefault(term_key, []).append(row)
    sections: list[dict] = []
    for specialization, terms in by_spec.items():
        term_sections = []
        for (academic_year, semester), term_rows in terms.items():
            first = term_rows[0]
            semester_label = (getattr(first, "semester_label", None) or "").strip()
            if semester_label:
                term_label = semester_label
            else:
                label_parts = [p for p in (semester, academic_year) if p]
                term_label = " · ".join(label_parts) if label_parts else "Unknown term"
            term_sections.append(
                {
                    "term_label": term_label,
                    "academic_year": academic_year,
                    "semester": semester,
                    "rows": term_rows,
                }
            )
        sections.append(
            {
                "specialization": specialization,
                "term_sections": term_sections,
            }
        )
    return sections
