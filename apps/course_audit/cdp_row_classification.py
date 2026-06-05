"""
Classify CDP weekly distribution rows for Course Audit AI (CA-AI-2F).

Teaching-content rows are used for handout-to-topic mapping and CLO coverage.
Assessment, submission, exam, revision, and administrative rows are schedule context only.
"""

from __future__ import annotations

import re
from typing import Any

# Assessment / submission / exam events (not teachable weekly topics).
_ASSESSMENT_EVENT_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bmid\s*[- ]?sem(?:ester)?\s+exam\b",
        r"\bmid\s*[- ]?term\b",
        r"\bmidterm\b",
        r"\bfinal\s+exam(?:ination)?\b",
        r"\bend\s*[- ]?sem(?:ester)?\s+exam\b",
        r"\bcontinuous\s+assessment\b",
        r"\bassignment\s+submission\b",
        r"\bsubmission\s+of\s+assignment\b",
        r"\bproject\s+submission\b",
        r"\bpresentation\s+week\b",
        r"\boral\s+presentation\b",
        r"\brevision\s+week\b",
        r"\brevision\s+session\b",
        r"\bholiday\b",
        r"\bno\s+class\b",
        r"\bbreak\s+week\b",
        r"\bsite\s+visit\b",
        r"\bindustrial\s+visit\b",
        r"\bfield\s+trip\b",
        r"\bquiz\b",
        r"\btests?\b",
        r"\bexam(?:ination)?s?\b",
    )
)

# Row is ONLY an assessment/admin label (short titles).
_ASSESSMENT_ONLY_NORMALIZED: frozenset[str] = frozenset(
    {
        "test",
        "tests",
        "quiz",
        "quizzes",
        "exam",
        "exams",
        "midterm",
        "mid term",
        "mid sem exam",
        "mid-sem exam",
        "final exam",
        "final examination",
        "assignment submission",
        "submission of assignment",
        "project submission",
        "presentation",
        "revision",
        "revision week",
        "holiday",
        "no class",
        "break",
    }
)


def cdp_row_text_blob(row: dict[str, Any]) -> str:
    """Combine CDP row fields used for classification."""
    parts = [
        row.get("topic_title"),
        row.get("topic"),
        row.get("teaching_methods"),
        row.get("methods"),
        row.get("assessment_methods"),
        row.get("assessment"),
        row.get("week"),
        row.get("week_label"),
    ]
    return " ".join(str(p).strip() for p in parts if p and str(p).strip())


def is_teaching_content_row(row: dict[str, Any]) -> bool:
    """
    True when the row represents actual teaching content (not exam/submission/admin milestone).

    When uncertain, prefer True so genuine topics are not dropped.
    """
    if row.get("is_teaching_content") is False:
        return False
    if row.get("is_teaching_content") is True:
        return True

    text = cdp_row_text_blob(row)
    if not text:
        return True

    normalized = re.sub(r"\s+", " ", text.strip().lower())
    if normalized in _ASSESSMENT_ONLY_NORMALIZED:
        return False

    for pat in _ASSESSMENT_EVENT_PATTERNS:
        if pat.search(normalized):
            # Allow combined rows that clearly teach AND mention assessment in passing.
            teaching_signals = (
                "introduction",
                "concept",
                "model",
                "theory",
                "practical",
                "lab",
                "sql",
                "normalization",
                "database",
                "network",
                "routing",
                "vlan",
                "security",
                "er ",
                "entity",
                "relational",
                "hands-on",
                "tutorial",
            )
            if any(sig in normalized for sig in teaching_signals):
                continue
            return False

    return True


def teaching_rows(rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [r for r in (rows or []) if isinstance(r, dict) and is_teaching_content_row(r)]


def schedule_context_rows(rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [r for r in (rows or []) if isinstance(r, dict) and not is_teaching_content_row(r)]


def chunk_map_topic_index(full_index: dict[str, Any]) -> dict[str, Any]:
    """Topic index subset sent to chunk-map (teaching rows only)."""
    theory = list((full_index or {}).get("theory_rows") or [])
    practical = list((full_index or {}).get("practical_rows") or [])
    return {
        "schema_version": (full_index or {}).get("schema_version") or "cdp_topic_index_v1",
        "theory_rows": teaching_rows(theory),
        "practical_rows": teaching_rows(practical),
        "schedule_context_note": (
            "Exam, test, submission, revision, and administrative weeks are listed separately "
            "as schedule_context_rows — do not treat them as missing handout topics."
        ),
        "schedule_context_rows": schedule_context_rows(theory) + schedule_context_rows(practical),
    }


def annotate_cdp_topic_row(row: dict[str, Any]) -> dict[str, Any]:
    """Return row copy with is_teaching_content flag."""
    out = dict(row)
    out["is_teaching_content"] = is_teaching_content_row(out)
    return out
