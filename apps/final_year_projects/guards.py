"""
Phase 1 vs later boundaries for Final Year Projects.

Full legacy FYP workflow (HoU queue/decisions, DOCX export, legacy per-proposal paths, etc.)
stays behind ``FYP_ENABLE_ADVANCED_WORKFLOW`` (deferred).

Supervisor assignment + joint proposal submission (Phase 2) use ``FYP_ENABLE_SUPERVISOR_PROPOSALS``.

Panel review + modification return (Phase 3) use ``FYP_ENABLE_PANEL_REVIEW`` and require Phase 2 enabled.

AI-assisted review + Level Project Coordinator decision (Phase C5B) use
``FYP_ENABLE_AI_PROPOSAL_REVIEW`` / ``FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW`` (mock backend only).

Student assignment (Phase 4) uses ``FYP_ENABLE_STUDENT_ASSIGNMENT`` and requires Phase 2 + a proposal review path.
Students are assigned only after Head of Unit package approval.

HoU package approval (Phase 4) uses ``FYP_ENABLE_HOU_APPROVAL`` (requires Phase 2 + a proposal review path).
HoU submission does not require students to be assigned first.
"""

from __future__ import annotations

from django.conf import settings
from django.http import Http404


def require_fyp_advanced_workflow() -> None:
    """Raise Http404 so deep URLs do not advertise unfinished full workflow."""
    if not getattr(settings, "FYP_ENABLE_ADVANCED_WORKFLOW", False):
        raise Http404("Not found")


def require_fyp_supervisor_proposals() -> None:
    """Raise Http404 when Phase 2 supervisor proposal flows are disabled."""
    if not getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False):
        raise Http404("Not found")


def require_fyp_panel_review() -> None:
    """Phase 3 panel review; requires Phase 2 and the narrow panel flag."""
    if not getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False):
        raise Http404("Not found")
    if not getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False):
        raise Http404("Not found")


def require_fyp_proposal_review_path() -> None:
    """Panel path or AI/coordinator path (C5B); requires Phase 2."""
    require_fyp_supervisor_proposals()
    panel = getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False)
    ai = getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False)
    coordinator = getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False)
    if not (panel or ai or coordinator):
        raise Http404("Not found")


def require_fyp_proposal_revision() -> None:
    """Supervisor revision after panel or coordinator return."""
    require_fyp_supervisor_proposals()
    panel = getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False)
    ai_coord = getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False) and getattr(
        settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False
    )
    if not (panel or ai_coord):
        raise Http404("Not found")


def require_fyp_student_assignment() -> None:
    """Phase 4 student assignment; requires Phase 2, a review path, and narrow student flag."""
    require_fyp_proposal_review_path()
    if not getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False):
        raise Http404("Not found")


def require_fyp_hou_approval() -> None:
    """Phase 4 HoU package review; requires a proposal review path and narrow HoU flag."""
    require_fyp_proposal_review_path()
    if not getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False):
        raise Http404("Not found")
