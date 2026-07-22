"""
Handler-to-section assignment helpers for CIMS verification packages.
"""

from __future__ import annotations

from django.contrib.auth.models import User

from apps.final_results.models import FinalResultsOffering
from apps.final_results.section_access import (
    get_course_coordinator_for_offering,
    get_cdp_section_lecturer_assignments,
    normalize_section_label,
)
from apps.final_results.section_contributions import (
    get_section_contributions_for_offering,
    sync_section_contributions,
)


def _section_sort_key(section: str) -> tuple[int, str | int]:
    if section.isdigit():
        return (0, int(section))
    return (1, section)


def offering_cims_section_labels(offering: FinalResultsOffering) -> list[str]:
    """
    Sorted normalized section labels for an offering.

    Union of roster section numbers and section contribution labels.
    Falls back to ["1"] only when no section labels exist anywhere.
    """
    labels: set[str] = set()
    for raw in offering.roster_entries.values_list("section_number", flat=True):
        normalized = normalize_section_label(raw)
        if normalized:
            labels.add(normalized)

    if offering.source_cdp_id:
        sync_section_contributions(offering)
        for raw in get_section_contributions_for_offering(offering).values_list("section_label", flat=True):
            normalized = normalize_section_label(raw)
            if normalized:
                labels.add(normalized)

    if labels:
        return sorted(labels, key=_section_sort_key)

    if offering.roster_entries.exists():
        return ["1"]
    return []


def get_cims_handler_section_map(offering: FinalResultsOffering) -> dict[User, list[str]]:
    """
    Map each responsible handler to their assigned normalized section labels.

    Non-coordinator section lecturers come from FinalResultsSectionContribution /
    CDP assignments. Coordinator-handled sections are roster sections not assigned
    to contribution lecturers.
    """
    all_sections = set(offering_cims_section_labels(offering))
    handler_sections: dict[int, set[str]] = {}

    if offering.source_cdp_id:
        sync_section_contributions(offering)
        for contribution in get_section_contributions_for_offering(offering):
            section = normalize_section_label(contribution.section_label)
            if not section:
                continue
            handler_sections.setdefault(contribution.lecturer_id, set()).add(section)

        coordinator = get_course_coordinator_for_offering(offering)
        if coordinator:
            coordinator_sections = all_sections - {
                section for sections in handler_sections.values() for section in sections
            }
            if coordinator_sections:
                handler_sections.setdefault(coordinator.id, set()).update(coordinator_sections)
    else:
        owner = offering.created_by or get_course_coordinator_for_offering(offering)
        if owner and all_sections:
            handler_sections[owner.id] = set(all_sections)
        elif owner:
            handler_sections[owner.id] = {"1"}

    ordered: dict[User, list[str]] = {}
    user_ids = sorted(handler_sections.keys())
    users = User.objects.in_bulk(user_ids)
    for user_id in user_ids:
        user = users.get(user_id)
        if not user:
            continue
        ordered[user] = sorted(handler_sections[user_id], key=_section_sort_key)
    return ordered


def assigned_sections_for_handler(offering: FinalResultsOffering, handler) -> list[str]:
    """Normalized section labels owned by the handler on this offering."""
    if not handler:
        return []
    handler_map = get_cims_handler_section_map(offering)
    for user, sections in handler_map.items():
        if user.id == getattr(handler, "id", handler):
            return list(sections)
    return []
