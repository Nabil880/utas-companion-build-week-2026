"""Branch backfill helpers for legacy FinalResultsOffering rows."""

from __future__ import annotations

from collections import defaultdict

from apps.accounts.models import StaffProfile
from apps.cdp_builder.models import CDPDocument
from apps.final_results.models import FinalResultsOffering
from apps.final_results.term_from_cdp import semester_and_year_for_cdp


def cdp_matches_offering_term(cdp: CDPDocument, offering: FinalResultsOffering) -> bool:
    cdp_sem, cdp_ay = semester_and_year_for_cdp(
        semester_raw=cdp.semester or "",
        academic_year_raw=cdp.academic_year or "",
    )
    off_sem = (offering.semester or "").strip()
    off_ay = (offering.academic_year or "").strip()
    if cdp_ay.casefold() != off_ay.casefold():
        return False
    if cdp_sem.casefold() == off_sem.casefold():
        return True
    raw_sem = (cdp.semester or "").strip()
    return raw_sem.casefold() == off_sem.casefold()


def match_approved_cdp_for_offering(offering: FinalResultsOffering) -> CDPDocument | None:
    """Best-effort approved CDP match for backfill (course + term + owner when possible)."""
    candidates = [
        cdp
        for cdp in CDPDocument.objects.filter(
            course_code__iexact=offering.course.code,
            status="APPROVED",
        ).select_related("owner")
        if cdp_matches_offering_term(cdp, offering)
    ]
    if not candidates:
        return None
    owner_matches = [cdp for cdp in candidates if cdp.owner_id == offering.created_by_id]
    if len(owner_matches) == 1:
        return owner_matches[0]
    if len(candidates) == 1:
        return candidates[0]
    return None


def propose_offering_branch_backfill(
    offering: FinalResultsOffering,
) -> tuple[str, CDPDocument | None, str]:
    """
    Propose branch and optional source CDP for a legacy offering.

    Returns (branch, source_cdp, reason).
    branch empty string means unresolved.
    """
    existing_branch = (offering.branch or "").strip()
    if existing_branch:
        return existing_branch, offering.source_cdp, "already_set"

    if offering.source_cdp_id:
        cdp = offering.source_cdp
        if cdp and (cdp.branch or "").strip():
            return cdp.branch.strip(), cdp, "source_cdp_linked"

    matched = match_approved_cdp_for_offering(offering)
    if matched and (matched.branch or "").strip():
        return matched.branch.strip(), matched, "matched_approved_cdp"

    profile = StaffProfile.objects.filter(user_id=offering.created_by_id).first()
    if profile and (profile.branch or "").strip():
        return profile.branch.strip(), matched, "creator_staff_profile"

    if matched and not (matched.branch or "").strip():
        return "", matched, "matched_cdp_branch_blank"
    if matched:
        return "", matched, "ambiguous_cdp_match"
    return "", None, "no_match"


def find_proposed_duplicate_keys(
    proposals: list[tuple[FinalResultsOffering, str]],
) -> list[tuple[int, str, str, str, list[int]]]:
    """
    Return groups that would violate (course, semester, academic_year, branch) after apply.

    Each item: (course_id, semester, academic_year, branch, [offering_ids])
    """
    buckets: dict[tuple[int, str, str, str], list[int]] = defaultdict(list)
    for offering, branch in proposals:
        key = (
            offering.course_id,
            (offering.semester or "").strip(),
            (offering.academic_year or "").strip(),
            branch,
        )
        buckets[key].append(offering.pk)
    return [
        (course_id, semester, academic_year, branch, ids)
        for (course_id, semester, academic_year, branch), ids in buckets.items()
        if len(ids) > 1
    ]
