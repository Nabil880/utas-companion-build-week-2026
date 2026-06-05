"""Database-backed settings for transcript ZIP import (anchor term, etc.)."""

from __future__ import annotations

from django.conf import settings

from apps.catalog.term_sequence import resolve_term_row


def get_or_create_default_import_settings():
    from .models import AdvisingImportSettings

    obj, _ = AdvisingImportSettings.objects.get_or_create(code="DEFAULT", defaults={})
    return obj


def get_effective_anchor_term_label() -> str | None:
    """Fixed pivot: DB (superuser UI), then env ADVISING_IMPORT_ANCHOR_TERM_LABEL, then None (calendar-year anchor)."""
    from .models import AdvisingImportSettings

    row = AdvisingImportSettings.objects.filter(code="DEFAULT").first()
    if row and (row.transcript_anchor_term_label or "").strip():
        return row.transcript_anchor_term_label.strip()
    env = (getattr(settings, "ADVISING_IMPORT_ANCHOR_TERM_LABEL", None) or "").strip()
    return env or None


def describe_effective_anchor_for_display() -> str:
    """Short string for the advising list UI."""
    label = get_effective_anchor_term_label()
    if not label:
        return "Automatic (latest term in the current calendar year)"
    row = resolve_term_row(label)
    if row:
        return f"Fixed pivot: {row.term_label} (semester #{row.semester_number})"
    return f"Fixed pivot: {label} (not found in catalog — imports will fall back to automatic)"


def get_effective_max_semester_gap() -> int:
    """Max steps behind anchor; DB overrides env ADVISING_IMPORT_MAX_SEMESTER_GAP."""
    from .models import AdvisingImportSettings

    row = AdvisingImportSettings.objects.filter(code="DEFAULT").first()
    if row and row.max_semester_gap is not None:
        return max(0, int(row.max_semester_gap))
    return max(0, int(getattr(settings, "ADVISING_IMPORT_MAX_SEMESTER_GAP", 12)))


def describe_gap_for_display() -> str:
    from .models import AdvisingImportSettings

    row = AdvisingImportSettings.objects.filter(code="DEFAULT").first()
    eff = get_effective_max_semester_gap()
    env_default = int(getattr(settings, "ADVISING_IMPORT_MAX_SEMESTER_GAP", 12))
    if row and row.max_semester_gap is not None:
        return f"Semester gap: {eff} (saved in database)"
    return f"Semester gap: {eff} (environment default {env_default})"
