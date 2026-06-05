"""Cooperative cancellation for background AI analysis (Celery) when profiles are deleted."""

from __future__ import annotations

import logging

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

_CACHE_PREFIX = "advising:ai_cancel:"
_CACHE_TTL = 3600


def mark_profile_ai_cancelled(profile_id: int) -> None:
    """Call before deleting a profile so running/queued workers exit early."""
    cache.set(f"{_CACHE_PREFIX}{int(profile_id)}", 1, _CACHE_TTL)


def clear_profile_ai_cancelled(profile_id: int) -> None:
    """Clear when starting a new analysis run for this profile."""
    cache.delete(f"{_CACHE_PREFIX}{int(profile_id)}")


def is_profile_ai_cancelled(profile_id: int) -> bool:
    return cache.get(f"{_CACHE_PREFIX}{int(profile_id)}") is not None


def mark_many_profiles_ai_cancelled(profile_ids: list[int]) -> None:
    for pid in profile_ids:
        mark_profile_ai_cancelled(pid)


def revoke_advising_profile_celery_task(task_id: str | None) -> None:
    """Remove a queued task from the broker and optionally terminate a running worker child."""
    if not task_id:
        return
    try:
        from utascompanion.celery import app

        terminate = getattr(settings, "ADVISING_AI_CELERY_REVOKE_TERMINATE", False)
        app.control.revoke(task_id, terminate=terminate)
    except Exception as exc:
        logger.warning("Could not revoke advising analysis task %s: %s", task_id, exc)


class AdvisingAIAborted(Exception):
    """Raised when analysis should stop (profile removed or cancel flag set)."""
