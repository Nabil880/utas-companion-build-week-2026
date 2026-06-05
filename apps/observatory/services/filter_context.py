"""
Observatory term and filter context (Phase 4B / 4D).

Internal-only dataclasses and normalization helpers for academic year, semester, and
scope filtering. Phase 4D wires optional ``ObservatoryFilterContext`` into
``build_observatory_snapshot`` for **Filter Validation Lab preview only** (not AI scans).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from apps.catalog.leadership_course_scope import LeadershipCourseScope
from apps.catalog.term_sequence import normalize_term_label

# --- Warning codes (stable strings; not shown in operational UI yet) -----------

WARN_TERM_ALL_TIME = "observatory_term_all_time_context"
WARN_TERM_ACADEMIC_YEAR_UNPARSEABLE = "observatory_term_academic_year_unparseable"
WARN_TERM_SEMESTER_UNPARSEABLE = "observatory_term_semester_unparseable"
WARN_TERM_MISSING_ACADEMIC_YEAR = "observatory_term_missing_academic_year"
WARN_TERM_MISSING_SEMESTER = "observatory_term_missing_semester"
WARN_TERM_PARTIAL_CONTEXT = "observatory_term_partial_context"
WARN_TERM_MAPPING_ASSUMPTION_S1_FALL = "observatory_term_mapping_assumption_s1_fall_s2_spring"
WARN_SCOPE_EMPTY_COURSE_SET = "observatory_scope_empty_course_set"
WARN_TERM_COURSE_AUDIT_UNKNOWN_SOURCE = "observatory_term_course_audit_unknown_source"
WARN_TERM_COURSE_AUDIT_FROM_SNAPSHOT_JSON = "observatory_term_course_audit_from_snapshot_json"
WARN_TERM_ACADEMIC_OPERATIONS_METADATA_ABSENT = "observatory_term_academic_operations_metadata_absent"
WARN_TERM_ADVISING_TERM_LABEL_EMPTY = "observatory_term_advising_term_label_empty"


# --- Academic year (canonical ``YYYY-YY``) ------------------------------------


def _strip_year(raw: str | None) -> str:
    if raw is None:
        return ""
    return str(raw).strip()


def normalize_observatory_academic_year(raw: str | None) -> str | None:
    """
    Normalize free-text academic year to canonical ``YYYY-YY`` (second year last two digits).

    Supported examples (non-exhaustive): ``2025-26``, ``2025/26``, ``2025–26`` (en-dash),
    ``2025 - 2026``, ``2025/2026``, ``2025  2026``.

    Conservative: requires the second calendar year to equal the first + 1
    (after resolving two-digit second years). Otherwise returns ``None``.
    """
    s = _strip_year(raw)
    if not s:
        return None

    # Normalize unicode dashes to ASCII hyphen for pattern matching
    norm = " ".join(s.replace("\u2013", "-").replace("\u2014", "-").split()).strip()

    # Two full years with separators or spaces: 2025 - 2026, 2025/2026, 2025  2026
    m2 = re.fullmatch(
        r"(?P<y1>20\d{2})\s*[-/\s]+\s*(?P<y2>20\d{2})\s*",
        norm,
    )
    if m2:
        y1 = int(m2.group("y1"))
        y2 = int(m2.group("y2"))
        if y2 == y1 + 1:
            return f"{y1}-{str(y2)[-2:]}"
        return None

    # Year + two-digit suffix: 2025-26, 2025/26, 2025–26
    m1 = re.fullmatch(r"(?P<y1>20\d{2})\s*[-/]\s*(?P<yy>\d{2})\s*", norm)
    if m1:
        y1 = int(m1.group("y1"))
        yy = int(m1.group("yy"))
        century = (y1 // 100) * 100
        y2 = century + yy
        if y2 <= y1:
            y2 += 100
        if y2 == y1 + 1:
            return f"{y1}-{str(y2)[-2:]}"
        return None

    return None


# --- Semester buckets: Fall | Spring | Summer ---------------------------------


def normalize_observatory_semester(raw: str | None) -> tuple[str | None, tuple[str, ...]]:
    """
    Map semester-like labels to canonical buckets ``Fall``, ``Spring``, or ``Summer``.

    UTAS working assumption (documented warning when triggered):
    Semester 1 / S1 → Fall; Semester 2 / S2 → Spring; Semester 3 / S3 → Summer.

    Returns ``(canonical_semester_or_none, extra_warning_codes)``.
    """
    if raw is None:
        return None, ()
    s = str(raw).strip()
    if not s:
        return None, ()

    extra: list[str] = []
    u = s.upper()
    # Certificate / enum style
    if u in ("SEMESTER_1",):
        extra.append(WARN_TERM_MAPPING_ASSUMPTION_S1_FALL)
        return "Fall", tuple(extra)
    if u in ("SEMESTER_2",):
        extra.append(WARN_TERM_MAPPING_ASSUMPTION_S1_FALL)
        return "Spring", tuple(extra)
    if u in ("SEMESTER_3", "SUMMER"):
        if u == "SEMESTER_3":
            extra.append(WARN_TERM_MAPPING_ASSUMPTION_S1_FALL)
        return "Summer", tuple(extra)

    if u in ("FALL", "AUTUMN"):
        return "Fall", ()
    if u in ("SPRING",):
        return "Spring", ()
    if u in ("SUMMER",):
        return "Summer", ()

    if u in ("S1",):
        extra.append(WARN_TERM_MAPPING_ASSUMPTION_S1_FALL)
        return "Fall", tuple(extra)
    if u in ("S2",):
        extra.append(WARN_TERM_MAPPING_ASSUMPTION_S1_FALL)
        return "Spring", tuple(extra)
    if u in ("S3",):
        extra.append(WARN_TERM_MAPPING_ASSUMPTION_S1_FALL)
        return "Summer", tuple(extra)

    if u in ("SEMESTER 1", "1") or re.fullmatch(r"SEMESTER\s*1", u):
        extra.append(WARN_TERM_MAPPING_ASSUMPTION_S1_FALL)
        return "Fall", tuple(extra)
    if u in ("SEMESTER 2", "2") or re.fullmatch(r"SEMESTER\s*2", u):
        extra.append(WARN_TERM_MAPPING_ASSUMPTION_S1_FALL)
        return "Spring", tuple(extra)
    if u in ("SEMESTER 3", "3") or re.fullmatch(r"SEMESTER\s*3", u):
        extra.append(WARN_TERM_MAPPING_ASSUMPTION_S1_FALL)
        return "Summer", tuple(extra)

    # Title case single token e.g. Fall
    title = s[:1].upper() + s[1:].lower() if s else ""
    if title in ("Fall", "Spring", "Summer"):
        return title, ()

    return None, ()


def build_canonical_term_label(
    normalized_academic_year: str | None,
    normalized_semester: str | None,
) -> str:
    """
    Build Observatory canonical term label ``\"{YYYY-YY} {Fall|Spring|Summer}\"``.

    Returns empty string if either input is missing.
    """
    ay = (normalized_academic_year or "").strip()
    sem = (normalized_semester or "").strip()
    if not ay or not sem:
        return ""
    return f"{ay} {sem}"


def _merge_warnings(*parts: tuple[str, ...]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for part in parts:
        for w in part:
            if w not in seen:
                seen.add(w)
                out.append(w)
    return tuple(out)


@dataclass(frozen=True)
class ObservatoryTermContext:
    """Resolved academic period for future Observatory filtering (not persisted in 4B)."""

    academic_year: str
    semester: str
    normalized_academic_year: str | None
    normalized_semester: str | None
    canonical_term_label: str
    is_all_time: bool
    raw_input: dict[str, str | None] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()

    def to_jsonable(self) -> dict[str, Any]:
        return {
            "academic_year": self.academic_year,
            "semester": self.semester,
            "normalized_academic_year": self.normalized_academic_year,
            "normalized_semester": self.normalized_semester,
            "canonical_term_label": self.canonical_term_label,
            "is_all_time": self.is_all_time,
            "warnings": sorted(self.warnings),
            "raw_input": dict(self.raw_input),
        }


def observatory_term_context_all_time() -> ObservatoryTermContext:
    """Explicit 'no term window' context for future all-time aggregates."""
    return ObservatoryTermContext(
        academic_year="",
        semester="",
        normalized_academic_year=None,
        normalized_semester=None,
        canonical_term_label="",
        is_all_time=True,
        raw_input={},
        warnings=(WARN_TERM_ALL_TIME,),
    )


def build_observatory_term_context(
    *,
    academic_year: str | None,
    semester: str | None,
) -> ObservatoryTermContext:
    """
    Build a term context from raw string inputs (trimmed originals preserved).

    Adds warning codes for missing parts, parse failures, or partial coverage.
    """
    raw_ay = _strip_year(academic_year)
    raw_sem = _strip_year(semester)
    raw_input: dict[str, str | None] = {
        "academic_year": academic_year,
        "semester": semester,
    }

    warnings: list[str] = []
    n_ay = normalize_observatory_academic_year(raw_ay) if raw_ay else None
    if raw_ay and n_ay is None:
        warnings.append(WARN_TERM_ACADEMIC_YEAR_UNPARSEABLE)
    elif not raw_ay:
        warnings.append(WARN_TERM_MISSING_ACADEMIC_YEAR)

    n_sem, sem_extra = normalize_observatory_semester(raw_sem) if raw_sem else (None, ())
    warnings.extend(sem_extra)
    if raw_sem and n_sem is None:
        warnings.append(WARN_TERM_SEMESTER_UNPARSEABLE)
    elif not raw_sem:
        warnings.append(WARN_TERM_MISSING_SEMESTER)

    canonical = build_canonical_term_label(n_ay, n_sem)

    if (not raw_ay or not raw_sem) or (n_ay is None or n_sem is None):
        warnings.append(WARN_TERM_PARTIAL_CONTEXT)

    return ObservatoryTermContext(
        academic_year=raw_ay,
        semester=raw_sem,
        normalized_academic_year=n_ay,
        normalized_semester=n_sem,
        canonical_term_label=canonical,
        is_all_time=False,
        raw_input=raw_input,
        warnings=_merge_warnings(tuple(warnings)),
    )


# --- Module-facing thin normalizers --------------------------------------------


def normalize_cdp_term(
    academic_year: str | None,
    semester: str | None,
) -> ObservatoryTermContext:
    """Normalize CDP document-style ``academic_year`` / ``semester`` strings."""
    return build_observatory_term_context(academic_year=academic_year, semester=semester)


def normalize_exam_moderation_term(
    academic_year: str | None,
    semester: str | None,
) -> ObservatoryTermContext:
    """Normalize exam moderation request term fields (same string shape as CDP today)."""
    return build_observatory_term_context(academic_year=academic_year, semester=semester)


def normalize_final_results_term(
    academic_year: str | None,
    semester: str | None,
) -> ObservatoryTermContext:
    """Normalize final results offering term fields."""
    return build_observatory_term_context(academic_year=academic_year, semester=semester)


def normalize_certificate_term(
    academic_year: str | None,
    semester: str | None,
) -> ObservatoryTermContext:
    """
    Normalize certificate ``academic_year`` (free text) and ``semester`` (may be enum value).

    ``semester`` may be values like ``SEMESTER_1`` from ``CertificateRequest.Semester``.
    """
    return build_observatory_term_context(academic_year=academic_year, semester=semester)


@dataclass(frozen=True)
class AdvisingTermNormalizationResult:
    """Read-only hints from an advising timetable ``term_label`` (catalog alignment)."""

    raw_term_label: str
    catalog_normalized_label: str
    warnings: tuple[str, ...] = ()


def normalize_advising_term_label(term_label: str | None) -> AdvisingTermNormalizationResult:
    """
    Align advising ``term_label`` with ``catalog.term_sequence.normalize_term_label``.

    Does **not** produce ``YYYY-YY`` academic-year canon; callers combine with other rules later.
    """
    raw = _strip_year(term_label)
    if not raw:
        return AdvisingTermNormalizationResult(
            raw_term_label="",
            catalog_normalized_label="",
            warnings=(WARN_TERM_ADVISING_TERM_LABEL_EMPTY, WARN_TERM_PARTIAL_CONTEXT),
        )
    cat = normalize_term_label(raw)
    if not cat:
        return AdvisingTermNormalizationResult(
            raw_term_label=raw,
            catalog_normalized_label="",
            warnings=(WARN_TERM_SEMESTER_UNPARSEABLE, WARN_TERM_PARTIAL_CONTEXT),
        )
    return AdvisingTermNormalizationResult(raw_term_label=raw, catalog_normalized_label=cat, warnings=())


@dataclass(frozen=True)
class CourseAuditTermExtraction:
    """Best-effort term extraction for course audit rows (read-only; not used in metrics yet)."""

    source: str  # cdp_link | snapshot_json | unknown
    normalized_academic_year: str | None
    normalized_semester: str | None
    canonical_term_label: str
    warnings: tuple[str, ...] = ()


def _snapshot_json_term(d: Any) -> tuple[str, str]:
    """Pull academic_year / semester from nested CDP-style snapshot dicts."""
    if not isinstance(d, Mapping):
        return "", ""
    doc = d.get("doc")
    if isinstance(doc, Mapping):
        ay = _strip_year(doc.get("academic_year"))
        sem = _strip_year(doc.get("semester"))
        if ay or sem:
            return ay, sem
    course = d.get("course")
    if isinstance(course, Mapping):
        ay = _strip_year(course.get("academic_year"))
        sem = _strip_year(course.get("semester"))
        if ay or sem:
            return ay, sem
    ay = _strip_year(d.get("academic_year"))
    sem = _strip_year(d.get("semester"))
    return ay, sem


def extract_course_audit_term(request: Any) -> CourseAuditTermExtraction:
    """
    Read-only term extraction for ``CourseAuditRequest``-like objects.

    Order: (1) linked ``cdp_document`` fields; (2) ``audit_input_snapshot_json``;
    (3) ``audit_truth_snapshot_json`` shallow / nested ``doc`` / ``course`` keys.
    """
    warnings: list[str] = []
    cdp = getattr(request, "cdp_document", None)
    if cdp is not None:
        ay = _strip_year(getattr(cdp, "academic_year", None))
        sem = _strip_year(getattr(cdp, "semester", None))
        if ay or sem:
            ctx = normalize_cdp_term(ay or None, sem or None)
            return CourseAuditTermExtraction(
                source="cdp_link",
                normalized_academic_year=ctx.normalized_academic_year,
                normalized_semester=ctx.normalized_semester,
                canonical_term_label=ctx.canonical_term_label,
                warnings=ctx.warnings,
            )

    for attr in ("audit_input_snapshot_json", "audit_truth_snapshot_json"):
        blob = getattr(request, attr, None)
        if isinstance(blob, Mapping):
            ay, sem = _snapshot_json_term(blob)
            if ay or sem:
                ctx = normalize_cdp_term(ay or None, sem or None)
                w = list(ctx.warnings)
                w.append(WARN_TERM_COURSE_AUDIT_FROM_SNAPSHOT_JSON)
                return CourseAuditTermExtraction(
                    source="snapshot_json",
                    normalized_academic_year=ctx.normalized_academic_year,
                    normalized_semester=ctx.normalized_semester,
                    canonical_term_label=ctx.canonical_term_label,
                    warnings=tuple(dict.fromkeys(w)),
                )

    warnings.append(WARN_TERM_COURSE_AUDIT_UNKNOWN_SOURCE)
    return CourseAuditTermExtraction(
        source="unknown",
        normalized_academic_year=None,
        normalized_semester=None,
        canonical_term_label="",
        warnings=tuple(warnings),
    )


@dataclass(frozen=True)
class AcademicOperationsTermHints:
    """Hints from ``OperationsTask.generation_metadata_json`` (read-only)."""

    has_metadata: bool
    academic_term_label: str | None
    catalog_normalized_term_label: str
    warnings: tuple[str, ...] = ()


def extract_academic_operations_term_metadata(task: Any) -> AcademicOperationsTermHints:
    """
    Read ``generation_metadata_json`` for term hints (``academic_term_label``, etc.).

    Returns ``has_metadata=False`` when absent or not a dict.
    """
    meta = getattr(task, "generation_metadata_json", None)
    if not meta or not isinstance(meta, Mapping):
        return AcademicOperationsTermHints(
            has_metadata=False,
            academic_term_label=None,
            catalog_normalized_term_label="",
            warnings=(WARN_TERM_ACADEMIC_OPERATIONS_METADATA_ABSENT,),
        )
    label_raw = meta.get("academic_term_label")
    label = str(label_raw).strip() if label_raw is not None else ""
    if not label:
        return AcademicOperationsTermHints(
            has_metadata=True,
            academic_term_label=None,
            catalog_normalized_term_label="",
            warnings=(WARN_TERM_ACADEMIC_OPERATIONS_METADATA_ABSENT,),
        )
    cat = normalize_term_label(label)
    return AcademicOperationsTermHints(
        has_metadata=True,
        academic_term_label=label,
        catalog_normalized_term_label=cat,
        warnings=(),
    )


# --- Filter context (scope + term; not persisted) -----------------------------


@dataclass(frozen=True)
class ObservatoryFilterContext:
    """Combines leadership course scope materialization with term context (Phase 4B)."""

    term_context: ObservatoryTermContext
    scope_type: str
    scope_label: str
    branch: str | None
    department: str | None
    unit: str | None
    specialization: str | None
    course_codes: tuple[str, ...]
    course_ids: tuple[int, ...]
    warnings: tuple[str, ...] = ()

    def to_jsonable(self) -> dict[str, Any]:
        codes = sorted(self.course_codes)
        ids = sorted(self.course_ids)
        warn = sorted(self.warnings)
        return {
            "term": self.term_context.to_jsonable(),
            "scope_type": self.scope_type,
            "scope_label": self.scope_label,
            "branch": self.branch,
            "department": self.department,
            "unit": self.unit,
            "specialization": self.specialization,
            "course_codes": codes,
            "course_codes_count": len(codes),
            "course_ids": ids,
            "course_ids_count": len(ids),
            "warnings": warn,
        }

    @classmethod
    def from_leadership_scope(
        cls,
        scope: LeadershipCourseScope,
        term_context: ObservatoryTermContext | None = None,
    ) -> ObservatoryFilterContext:
        """
        Build filter context from a resolved ``LeadershipCourseScope`` and optional term.

        When ``term_context`` is omitted, uses ``observatory_term_context_all_time()``.
        """
        tc = term_context if term_context is not None else observatory_term_context_all_time()
        w = list(_merge_warnings(tuple(scope.warnings), tuple(tc.warnings)))
        if not scope.course_codes:
            w.append(WARN_SCOPE_EMPTY_COURSE_SET)
        return cls(
            term_context=tc,
            scope_type=str(scope.scope_type),
            scope_label=str(scope.display_label),
            branch=scope.branch,
            department=scope.department,
            unit=scope.unit,
            specialization=scope.specialization,
            course_codes=tuple(scope.course_codes),
            course_ids=tuple(scope.course_ids),
            warnings=tuple(dict.fromkeys(w)),
        )


def observatory_filter_context_for_measurement_snapshot(fc: ObservatoryFilterContext) -> dict[str, Any]:
    """
    Flat JSON blob embedded on **filtered preview** snapshots only (``filter_context`` key).

    Combines term fields at the top level for validation lab readability.
    """
    tc = fc.term_context
    warn = sorted(dict.fromkeys([*fc.warnings, *tc.warnings]))
    return {
        "academic_year": tc.academic_year,
        "semester": tc.semester,
        "normalized_academic_year": tc.normalized_academic_year,
        "normalized_semester": tc.normalized_semester,
        "canonical_term_label": tc.canonical_term_label,
        "is_all_time": tc.is_all_time,
        "scope_type": fc.scope_type,
        "scope_label": fc.scope_label,
        "branch": fc.branch,
        "department": fc.department,
        "unit": fc.unit,
        "specialization": fc.specialization,
        "course_codes_count": len(fc.course_codes),
        "course_ids_count": len(fc.course_ids),
        "warnings": warn,
    }
