"""ZIP import rules: transcript freshness vs AcademicTermSequence and duplicate PDF detection."""

from __future__ import annotations

from django.conf import settings
from django.utils import timezone

from apps.catalog.term_sequence import resolve_term_row


def _anchor_term_row_for_import():
    """Row used as the 'current' term for freshness — not the farthest future term in the catalog.

    The catalog is seeded with many future years (e.g. through 2031). Using max(semester_number) globally
    made every real transcript look 'too old'. We anchor to the latest term in the **current calendar year**
    unless a fixed pivot is set (DB or env). See ``import_settings.get_effective_anchor_term_label``.
    """
    from apps.catalog.models import AcademicTermSequence

    from apps.advising.import_settings import get_effective_anchor_term_label

    label = get_effective_anchor_term_label()
    if label:
        row = resolve_term_row(label)
        if row:
            return row

    y = timezone.now().year
    qs = AcademicTermSequence.objects.filter(is_active=True, year__lte=y)
    row = qs.order_by("-semester_number").first()
    if row:
        return row
    return AcademicTermSequence.objects.filter(is_active=True).order_by("-semester_number").first()


def validate_transcript_semester_freshness(latest_semester_raw: str) -> tuple[bool, str]:
    """
    Ensure the last grades semester on the transcript is recent enough vs the catalog.

    Compares the transcript's latest term to an **anchor** term (fixed pivot from Advising import settings /
    env, else latest term in the current calendar year), not the globally newest seeded future term.

    Requires latest_row.semester_number >= anchor.semester_number - ADVISING_IMPORT_MAX_SEMESTER_GAP
    (unless ADVISING_IMPORT_MIN_LATEST_SEMESTER_NUMBER sets an explicit floor).

    If the catalog has no rows, validation is skipped (development / empty DB).
    """
    if not getattr(settings, "ADVISING_IMPORT_VALIDATE_LATEST_SEMESTER", True):
        return True, ""

    raw = (latest_semester_raw or "").strip()
    if not raw:
        return False, (
            "Could not detect the latest semester from the transcript. "
            "The PDF should show a last grades block with a line such as «Semester : 2025 Fall» "
            "or the legacy format «YYYY – YYYY ( Semester 1 )» for the most recent grades."
        )

    anchor_row = _anchor_term_row_for_import()
    if not anchor_row:
        return True, ""

    latest_row = resolve_term_row(raw)
    if not latest_row:
        return False, (
            f"Could not map the transcript's latest semester «{raw}» to an academic term in the catalog. "
            "Check that AcademicTermSequence includes this label, or that the transcript text is parsed correctly."
        )

    explicit_min = getattr(settings, "ADVISING_IMPORT_MIN_LATEST_SEMESTER_NUMBER", None)
    if explicit_min is not None and str(explicit_min).strip() != "":
        try:
            floor = int(explicit_min)
        except (TypeError, ValueError):
            floor = None
        if floor is not None and latest_row.semester_number < floor:
            return False, (
                f"The latest semester on this transcript ({latest_row.term_label}, semester #{latest_row.semester_number}) "
                f"is below the configured minimum ({floor}). Only recent transcripts are accepted."
            )
        return True, ""

    from apps.advising.import_settings import get_effective_max_semester_gap

    gap = max(0, int(get_effective_max_semester_gap()))
    min_sn = anchor_row.semester_number - gap
    if latest_row.semester_number < min_sn:
        return False, (
            f"The latest semester on this transcript ({latest_row.term_label}) is too old to import. "
            f"The comparison uses «{anchor_row.term_label}» (semester #{anchor_row.semester_number}) as the current-term anchor "
            f"(not the farthest future term in the catalog). "
            f"Accepted latest semester number is at least {min_sn} (within {gap} steps of that anchor). "
            "Upload a transcript that includes more recent grades, or ask a superuser to adjust the import anchor / gap on the Academic Advising page."
        )
    return True, ""
