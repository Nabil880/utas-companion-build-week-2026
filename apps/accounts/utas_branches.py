"""
Single source of truth for UTAS campus/branch values on StaffProfile.

YAML sync may optionally set `branch` per lecturer; if absent or invalid, sync does not
overwrite an existing profile's branch (updates), and new profiles default to Muscat.
"""
from __future__ import annotations

from django.db import models


class UtasBranch(models.TextChoices):
    MUSCAT = "Muscat", "Muscat"
    SHINAS = "Shinas", "Shinas"
    SOHAR = "Sohar", "Sohar"
    NIZWA = "Nizwa", "Nizwa"
    MUSANNAH = "Musannah", "Musannah"
    RUSTAQ = "Rustaq", "Rustaq"
    SALALAH = "Salalah", "Salalah"
    SUR = "Sur", "Sur"
    IBRA = "Ibra", "Ibra"
    IBRI = "Ibri", "Ibri"
    MUSANDAM = "Musandam", "Musandam"


def branch_from_config_value(raw) -> str | None:
    """
    Return the canonical branch string if raw matches a UtasBranch value (case-insensitive).
    Returns None if missing, blank, or unrecognized — callers apply default or preserve existing.
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    by_lower = {c.value.lower(): c.value for c in UtasBranch}
    return by_lower.get(s.lower())
