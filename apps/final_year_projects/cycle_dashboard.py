"""Cycle-level FYP action cards (navigation cleanup)."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser
from django.urls import reverse

from . import permissions as perm
from .home import user_fyp_role_flags
from .models import FYPCorrectionRequest, FYPCorrectionRequestStatus, FYPTemplate, FYPUnitCycle


def _card(*, key: str, title: str, description: str, url: str, badge: int | None = None) -> dict:
    return {
        "key": key,
        "title": title,
        "description": description,
        "url": url,
        "badge": badge,
    }


def _level_correction_pending_count(user: AbstractBaseUser, templates: list[FYPTemplate]) -> int:
    from .models import FYPTemplateProjectCoordinator

    levels = FYPTemplateProjectCoordinator.objects.filter(
        user=user, template_id__in=[t.pk for t in templates]
    ).values_list("template_id", "level")
    if not levels:
        return 0
    total = 0
    for template_id, level in levels:
        total += FYPCorrectionRequest.objects.filter(
            template_id=template_id,
            level=level,
            status=FYPCorrectionRequestStatus.REQUESTED,
        ).count()
    return total


def _cycle_correction_pending_count(templates: list[FYPTemplate]) -> int:
    if not templates:
        return 0
    from .metrics import _PENDING_CORRECTION_STATUSES

    return FYPCorrectionRequest.objects.filter(
        template_id__in=[t.pk for t in templates],
        status__in=_PENDING_CORRECTION_STATUSES,
    ).count()


def build_cycle_action_cards(
    user: AbstractBaseUser,
    *,
    cycle: FYPUnitCycle,
    visible_templates: list[FYPTemplate],
    rollup: dict | None = None,
) -> list[dict]:
    """Operational cycle actions — not shown on the specialization dashboard."""
    flags = user_fyp_role_flags(user)
    cards: list[dict] = []
    seen: set[str] = set()
    rollup = rollup or {}

    def add(card: dict) -> None:
        if card["key"] in seen:
            return
        seen.add(card["key"])
        cards.append(card)

    cycle_pk = cycle.pk

    if flags["hou"] and not flags["superuser"]:
        if getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False):
            add(
                _card(
                    key="approvals",
                    title="Approvals",
                    description="Head of Unit package review and decisions.",
                    url=reverse("final_year_projects:hou_queue"),
                )
            )
        add(
            _card(
                key="monitoring",
                title="Monitoring",
                description="Read-only overview of proposal progress in this cycle.",
                url=reverse("final_year_projects:cycle_monitoring", args=[cycle_pk]),
            )
        )
        return cards

    if flags["hod"] and not (flags["superuser"] or flags["pc"] or flags["upc"] or flags["hou"]):
        add(
            _card(
                key="monitoring",
                title="Monitoring",
                description="Read-only overview of FYP activity in your branch.",
                url=reverse("final_year_projects:cycle_monitoring", args=[cycle_pk]),
            )
        )
        return cards

    if flags["supervisor"] and not (
        flags["superuser"] or flags["pc"] or flags["upc"] or flags["level_pc"]
    ):
        return cards

    is_operational = flags["pc"] or flags["upc"] or flags["superuser"]
    is_level_pc = flags["level_pc"] and not is_operational

    if is_operational or is_level_pc:
        if visible_templates:
            add(
                _card(
                    key="assessment_plan",
                    title="Assessment Task Plan",
                    description="Prepare and confirm assessment task plans for this cycle.",
                    url=reverse("final_year_projects:cycle_assessment_plans", args=[cycle_pk]),
                )
            )
        if any(perm.user_may_export_docx(user, template) for template in visible_templates):
            add(
                _card(
                    key="exports",
                    title="Exports",
                    description="Download approved titles and current-state exports for this cycle.",
                    url=reverse("final_year_projects:cycle_exports", args=[cycle_pk]),
                )
            )
        add(
            _card(
                key="monitoring",
                title="Monitoring",
                description="Overview of approvals and assignments in this cycle.",
                url=reverse("final_year_projects:cycle_monitoring", args=[cycle_pk]),
            )
        )
        if getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False) and getattr(
            settings, "FYP_ENABLE_HOU_APPROVAL", False
        ):
            if perm.user_may_view_fyp_correction_pc_upc_queue(user):
                badge = rollup.get("correction_request_count") or _cycle_correction_pending_count(
                    visible_templates
                )
                add(
                    _card(
                        key="corrections",
                        title="Correction Requests",
                        description="Review and apply post-approval corrections for this cycle.",
                        url=reverse("final_year_projects:correction_queue"),
                        badge=badge or None,
                    )
                )
            elif is_level_pc:
                pending = _level_correction_pending_count(user, visible_templates)
                if pending:
                    add(
                        _card(
                            key="correction_level",
                            title="Correction Requests for My Level",
                            description="Review supervisor correction requests for your assigned level.",
                            url=reverse("final_year_projects:correction_level_queue"),
                            badge=pending,
                        )
                    )

    return cards
