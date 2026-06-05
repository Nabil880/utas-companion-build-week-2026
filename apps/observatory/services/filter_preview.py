"""
Observatory Filter Validation Lab — read-only preview (Phase 4C / 4D).

Builds cohort counts from GET parameters only. The lab can optionally compute a **second**
read-only measurement snapshot (Phase 4D) for validation; that path does not alter the
primary Observatory snapshot used for the hero, AI scans, persistence, Celery, or AuditLog.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from django.db.models import Q, QuerySet

from apps.catalog.leadership_course_scope import (
    LeadershipCourseScope,
    LeadershipScopeType,
    get_courses_for_branch,
    get_courses_for_department,
    get_courses_for_specialization,
    get_courses_for_unit,
    leadership_department_label_matches,
    leadership_unit_label_matches,
)
from apps.catalog.models import Course
from apps.catalog.term_sequence import normalize_term_label
from apps.observatory.services.filter_context import (
    WARN_SCOPE_EMPTY_COURSE_SET,
    ObservatoryFilterContext,
    ObservatoryTermContext,
    build_observatory_term_context,
    extract_course_audit_term,
    normalize_advising_term_label,
    normalize_observatory_academic_year,
    normalize_observatory_semester,
    observatory_term_context_all_time,
)

# GET parameter names (stable for docs / tests)
PREVIEW_ACADEMIC_YEAR = "preview_academic_year"
PREVIEW_SEMESTER = "preview_semester"
PREVIEW_SCOPE_TYPE = "preview_scope_type"
PREVIEW_SCOPE_VALUE = "preview_scope_value"

WARN_PREVIEW_BRANCH_VALUE_MISSING = "observatory_preview_branch_value_missing"
WARN_PREVIEW_DEPARTMENT_VALUE_MISSING = "observatory_preview_department_value_missing"
WARN_PREVIEW_UNIT_VALUE_MISSING = "observatory_preview_unit_value_missing"
WARN_PREVIEW_SPECIALIZATION_VALUE_MISSING = "observatory_preview_specialization_value_missing"
WARN_PREVIEW_SCOPE_TYPE_INVALID = "observatory_preview_scope_type_invalid"
WARN_PREVIEW_CERT_BRANCH_UNAVAILABLE = "observatory_preview_certificate_branch_scope_unavailable"
WARN_PREVIEW_CERT_SPECIALIZATION_UNAVAILABLE = "observatory_preview_certificate_specialization_scope_unavailable"
WARN_PREVIEW_ROW_COUNT_CAPPED = "observatory_preview_row_count_capped_at_2000"

_ROW_CAP = 2000


@dataclass(frozen=True)
class ObservatoryModulePreviewRow:
    module_label: str
    term_support_level: str
    scope_support_level: str
    total_rows_in_scope: int
    rows_matching_term: int
    rows_missing_term: int
    notes: str
    warning_codes: tuple[str, ...] = ()

    def to_jsonable(self) -> dict[str, Any]:
        return {
            "module_label": self.module_label,
            "term_support_level": self.term_support_level,
            "scope_support_level": self.scope_support_level,
            "total_rows_in_scope": self.total_rows_in_scope,
            "rows_matching_term": self.rows_matching_term,
            "rows_missing_term": self.rows_missing_term,
            "notes": self.notes,
            "warning_codes": sorted(self.warning_codes),
        }


@dataclass
class ObservatoryFilterPreview:
    term_context: ObservatoryTermContext
    filter_context: ObservatoryFilterContext
    selected_course_count: int
    selected_course_codes_sample: tuple[str, ...]
    selected_scope_label: str
    module_rows: list[ObservatoryModulePreviewRow]
    warnings: tuple[str, ...] = ()

    def to_jsonable(self) -> dict[str, Any]:
        return {
            "term": self.term_context.to_jsonable(),
            "filter": self.filter_context.to_jsonable(),
            "selected_course_count": self.selected_course_count,
            "selected_course_codes_sample": list(self.selected_course_codes_sample),
            "selected_scope_label": self.selected_scope_label,
            "module_rows": [r.to_jsonable() for r in self.module_rows],
            "warnings": sorted(self.warnings),
        }


def _get_str(params: Mapping[str, Any], key: str) -> str:
    v = params.get(key)
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        v = v[0] if v else ""
    return str(v).strip()


def _certificate_qs(scope: LeadershipCourseScope) -> QuerySet:
    from apps.certificates.models import CertificateRequest

    base = CertificateRequest.objects.all()
    st = scope.scope_type
    if st == LeadershipScopeType.NONE:
        return base.none()
    if st == LeadershipScopeType.GLOBAL:
        return base
    if st == LeadershipScopeType.UNIT:
        u = (scope.unit or "").strip()
        if not u:
            return base.none()
        ids = [
            pk
            for pk, snap in base.values_list("pk", "unit_snapshot")
            if leadership_unit_label_matches(u, snap or "")
        ]
        return base.filter(pk__in=ids)
    if st == LeadershipScopeType.DEPARTMENT:
        d = (scope.department or "").strip()
        if not d:
            return base.none()
        ids = [
            pk
            for pk, snap in base.values_list("pk", "department_snapshot")
            if leadership_department_label_matches(d, snap or "")
        ]
        return base.filter(pk__in=ids)
    return base.none()


def _certificate_semester_db_variants(norm_sem: str | None) -> list[str]:
    if not norm_sem:
        return []
    m = {
        "Fall": ["SEMESTER_1", "Fall", "fall", "FALL", "S1", "Semester 1"],
        "Spring": ["SEMESTER_2", "Spring", "spring", "SPRING", "S2", "Semester 2"],
        "Summer": ["SUMMER", "Summer", "summer", "SEMESTER_3", "S3", "Semester 3"],
    }
    return m.get(norm_sem, [norm_sem])


def _operations_tasks_qs(scope: LeadershipCourseScope) -> QuerySet:
    from apps.academic_operations.models import OperationsTask

    qs = OperationsTask.objects.filter(is_active=True).exclude(status=OperationsTask.STATUS_CANCELLED)
    st = scope.scope_type
    if st == LeadershipScopeType.NONE:
        return qs.none()
    if st == LeadershipScopeType.GLOBAL:
        return qs
    if st == LeadershipScopeType.UNIT:
        u = (scope.unit or "").strip()
        if not u:
            return qs.none()
        return qs.filter(scope_type=OperationsTask.SCOPE_UNIT, target_unit__icontains=u[:128])
    if st == LeadershipScopeType.DEPARTMENT:
        d = (scope.department or "").strip()
        if not d:
            return qs.none()
        return qs.filter(
            scope_type=OperationsTask.SCOPE_DEPARTMENT,
            target_department__icontains=d[:128],
        )
    return qs.none()


def _doc_matches_term(doc_ay: str, doc_sem: str, tc: ObservatoryTermContext) -> bool:
    if tc.is_all_time:
        return True
    if not tc.normalized_academic_year or not tc.normalized_semester:
        return False
    nay = normalize_observatory_academic_year(doc_ay)
    ns, _ = normalize_observatory_semester(doc_sem)
    return nay == tc.normalized_academic_year and ns == tc.normalized_semester


def _cert_row_matches_term(tc: ObservatoryTermContext, ay: str, sem: str) -> bool:
    if tc.is_all_time:
        return True
    if not tc.normalized_academic_year or not tc.normalized_semester:
        return False
    nay = normalize_observatory_academic_year(ay)
    if nay != tc.normalized_academic_year:
        return False
    sem_norm, _ = normalize_observatory_semester(sem)
    return sem_norm == tc.normalized_semester


def build_preview_leadership_scope(get_params: Mapping[str, Any]) -> LeadershipCourseScope:
    """Resolve preview course cohort from GET-like parameters (superuser validation only)."""
    st_raw = (_get_str(get_params, PREVIEW_SCOPE_TYPE) or "GLOBAL").upper()
    val = _get_str(get_params, PREVIEW_SCOPE_VALUE)
    warnings: list[str] = []

    try:
        st = LeadershipScopeType[st_raw]
    except KeyError:
        st = LeadershipScopeType.GLOBAL
        warnings.append(WARN_PREVIEW_SCOPE_TYPE_INVALID)

    def _materialize(qs: QuerySet, *, display: str, branch, department, unit, specialization) -> LeadershipCourseScope:
        ids = tuple(qs.values_list("pk", flat=True))
        codes = tuple(qs.values_list("code", flat=True))
        w = list(warnings)
        if not ids:
            w.append(WARN_SCOPE_EMPTY_COURSE_SET)
        conf = "low" if not ids else "high"
        return LeadershipCourseScope(
            scope_type=st,
            branch=branch,
            department=department,
            unit=unit,
            specialization=specialization,
            display_label=display,
            warnings=tuple(dict.fromkeys(w)),
            confidence=conf,
            course_ids=ids,
            course_codes=codes,
        )

    if st == LeadershipScopeType.GLOBAL:
        qs = Course.objects.filter(active=True).order_by("code")
        return _materialize(
            qs,
            display="Preview · Global (active courses)",
            branch=None,
            department=None,
            unit=None,
            specialization=None,
        )

    if st == LeadershipScopeType.BRANCH:
        if not val:
            warnings.append(WARN_PREVIEW_BRANCH_VALUE_MISSING)
            return LeadershipCourseScope(
                scope_type=LeadershipScopeType.NONE,
                branch=None,
                department=None,
                unit=None,
                specialization=None,
                display_label="Preview · Branch (missing value)",
                warnings=tuple(warnings + [WARN_SCOPE_EMPTY_COURSE_SET]),
                confidence="low",
                course_ids=tuple(),
                course_codes=tuple(),
            )
        qs = get_courses_for_branch(val)
        return _materialize(
            qs,
            display=f"Preview · Branch: {val}",
            branch=val,
            department=None,
            unit=None,
            specialization=None,
        )

    if st == LeadershipScopeType.DEPARTMENT:
        if not val:
            warnings.append(WARN_PREVIEW_DEPARTMENT_VALUE_MISSING)
            return LeadershipCourseScope(
                scope_type=LeadershipScopeType.NONE,
                branch=None,
                department=None,
                unit=None,
                specialization=None,
                display_label="Preview · Department (missing value)",
                warnings=tuple(warnings + [WARN_SCOPE_EMPTY_COURSE_SET]),
                confidence="low",
                course_ids=tuple(),
                course_codes=tuple(),
            )
        qs = get_courses_for_department(val, branch=None)
        return _materialize(
            qs,
            display=f"Preview · Department: {val}",
            branch=None,
            department=val,
            unit=None,
            specialization=None,
        )

    if st == LeadershipScopeType.UNIT:
        if not val:
            warnings.append(WARN_PREVIEW_UNIT_VALUE_MISSING)
            return LeadershipCourseScope(
                scope_type=LeadershipScopeType.NONE,
                branch=None,
                department=None,
                unit=None,
                specialization=None,
                display_label="Preview · Unit (missing value)",
                warnings=tuple(warnings + [WARN_SCOPE_EMPTY_COURSE_SET]),
                confidence="low",
                course_ids=tuple(),
                course_codes=tuple(),
            )
        qs = get_courses_for_unit(val, branch=None, department=None)
        return _materialize(
            qs,
            display=f"Preview · Unit: {val}",
            branch=None,
            department=None,
            unit=val,
            specialization=None,
        )

    if st == LeadershipScopeType.SPECIALIZATION:
        if not val:
            warnings.append(WARN_PREVIEW_SPECIALIZATION_VALUE_MISSING)
            return LeadershipCourseScope(
                scope_type=LeadershipScopeType.NONE,
                branch=None,
                department=None,
                unit=None,
                specialization=None,
                display_label="Preview · Specialization (missing value)",
                warnings=tuple(warnings + [WARN_SCOPE_EMPTY_COURSE_SET]),
                confidence="low",
                course_ids=tuple(),
                course_codes=tuple(),
            )
        qs = get_courses_for_specialization(val)
        return _materialize(
            qs,
            display=f"Preview · Specialization: {val}",
            branch=None,
            department=None,
            unit=None,
            specialization=val,
        )

    # NONE or unsupported for preview lab
    return LeadershipCourseScope(
        scope_type=LeadershipScopeType.NONE,
        branch=None,
        department=None,
        unit=None,
        specialization=None,
        display_label="Preview · Unsupported scope type",
        warnings=(WARN_PREVIEW_SCOPE_TYPE_INVALID, WARN_SCOPE_EMPTY_COURSE_SET),
        confidence="low",
        course_ids=tuple(),
        course_codes=tuple(),
    )


def build_preview_term_context(get_params: Mapping[str, Any]) -> ObservatoryTermContext:
    raw_ay = _get_str(get_params, PREVIEW_ACADEMIC_YEAR)
    raw_sem = _get_str(get_params, PREVIEW_SEMESTER)
    if not raw_ay and not raw_sem:
        return observatory_term_context_all_time()
    return build_observatory_term_context(academic_year=raw_ay or None, semester=raw_sem or None)


def _module_row_cdp(codes: set[str], tc: ObservatoryTermContext) -> ObservatoryModulePreviewRow:
    from apps.cdp_builder.models import CDPDocument

    if not codes:
        return ObservatoryModulePreviewRow(
            module_label="CDP Builder",
            term_support_level="unavailable",
            scope_support_level="course_based",
            total_rows_in_scope=0,
            rows_matching_term=0,
            rows_missing_term=0,
            notes="No courses in preview cohort.",
            warning_codes=(WARN_SCOPE_EMPTY_COURSE_SET,),
        )
    qs = CDPDocument.objects.filter(course_code__in=codes)
    total = qs.count()
    if tc.is_all_time:
        return ObservatoryModulePreviewRow(
            module_label="CDP Builder",
            term_support_level="partial",
            scope_support_level="course_based",
            total_rows_in_scope=total,
            rows_matching_term=total,
            rows_missing_term=0,
            notes="All-time preview: term filter not applied to row match counts.",
            warning_codes=(),
        )
    if not tc.normalized_academic_year or not tc.normalized_semester:
        return ObservatoryModulePreviewRow(
            module_label="CDP Builder",
            term_support_level="partial",
            scope_support_level="course_based",
            total_rows_in_scope=total,
            rows_matching_term=0,
            rows_missing_term=total,
            notes="Partial term context: exact term match counts require normalized year and semester.",
            warning_codes=tuple(tc.warnings),
        )
    capped = False
    rows = list(qs.values("academic_year", "semester")[:_ROW_CAP])
    if total > _ROW_CAP:
        capped = True
    match = sum(1 for r in rows if _doc_matches_term(r["academic_year"] or "", r["semester"] or "", tc))
    missing = max(0, total - match)
    w = []
    if capped:
        w.append(WARN_PREVIEW_ROW_COUNT_CAPPED)
    return ObservatoryModulePreviewRow(
        module_label="CDP Builder",
        term_support_level="exact",
        scope_support_level="course_based",
        total_rows_in_scope=total,
        rows_matching_term=match,
        rows_missing_term=missing,
        notes="Matched when normalized academic year and semester bucket equal document fields.",
        warning_codes=tuple(w),
    )


def _module_row_exam(codes: set[str], tc: ObservatoryTermContext) -> ObservatoryModulePreviewRow:
    from apps.exam_moderation.models import ExamModerationRequest

    if not codes:
        return ObservatoryModulePreviewRow(
            module_label="Exam Moderation",
            term_support_level="unavailable",
            scope_support_level="course_based",
            total_rows_in_scope=0,
            rows_matching_term=0,
            rows_missing_term=0,
            notes="No courses in preview cohort.",
            warning_codes=(WARN_SCOPE_EMPTY_COURSE_SET,),
        )
    qs = ExamModerationRequest.objects.filter(course_code__in=codes).exclude(status="CANCELLED")
    total = qs.count()
    if tc.is_all_time:
        return ObservatoryModulePreviewRow(
            module_label="Exam Moderation",
            term_support_level="partial",
            scope_support_level="course_based",
            total_rows_in_scope=total,
            rows_matching_term=total,
            rows_missing_term=0,
            notes="All-time preview: term filter not applied to row match counts.",
            warning_codes=(),
        )
    if not tc.normalized_academic_year or not tc.normalized_semester:
        return ObservatoryModulePreviewRow(
            module_label="Exam Moderation",
            term_support_level="partial",
            scope_support_level="course_based",
            total_rows_in_scope=total,
            rows_matching_term=0,
            rows_missing_term=total,
            notes="Partial term context: exact term match counts require normalized year and semester.",
            warning_codes=tuple(tc.warnings),
        )
    rows = list(qs.values("academic_year", "semester")[:_ROW_CAP])
    match = sum(1 for r in rows if _doc_matches_term(r["academic_year"] or "", r["semester"] or "", tc))
    missing = max(0, total - match)
    w = [WARN_PREVIEW_ROW_COUNT_CAPPED] if total > _ROW_CAP else []
    return ObservatoryModulePreviewRow(
        module_label="Exam Moderation",
        term_support_level="exact",
        scope_support_level="course_based",
        total_rows_in_scope=total,
        rows_matching_term=match,
        rows_missing_term=missing,
        notes="Matched when normalized academic year and semester bucket equal request fields.",
        warning_codes=tuple(w),
    )


def _module_row_course_audit(ids: set[int], tc: ObservatoryTermContext) -> ObservatoryModulePreviewRow:
    from apps.course_audit.models import CourseAuditRequest

    if not ids:
        return ObservatoryModulePreviewRow(
            module_label="Course Audit",
            term_support_level="derived",
            scope_support_level="course_based",
            total_rows_in_scope=0,
            rows_matching_term=0,
            rows_missing_term=0,
            notes="No courses in preview cohort.",
            warning_codes=(WARN_SCOPE_EMPTY_COURSE_SET,),
        )
    qs = CourseAuditRequest.objects.filter(course_id__in=ids, is_deleted=False).select_related("cdp_document")
    total_n = qs.count()
    match = 0
    any_snapshot = False
    for req in qs[:_ROW_CAP]:
        ext = extract_course_audit_term(req)
        if ext.source == "snapshot_json":
            any_snapshot = True
        if tc.is_all_time:
            match += 1
            continue
        if ext.canonical_term_label and tc.canonical_term_label and ext.canonical_term_label == tc.canonical_term_label:
            match += 1
        elif (
            ext.normalized_academic_year
            and ext.normalized_semester
            and ext.normalized_academic_year == tc.normalized_academic_year
            and ext.normalized_semester == tc.normalized_semester
        ):
            match += 1
    missing = max(0, total_n - match)
    w: list[str] = []
    if total_n > _ROW_CAP:
        w.append(WARN_PREVIEW_ROW_COUNT_CAPPED)
    scope_sup = "snapshot_based" if any_snapshot else "derived"
    return ObservatoryModulePreviewRow(
        module_label="Course Audit",
        term_support_level="derived",
        scope_support_level=scope_sup,
        total_rows_in_scope=total_n,
        rows_matching_term=match,
        rows_missing_term=missing,
        notes="Term derived from linked CDP or audit snapshot JSON when present; may miss rows without either.",
        warning_codes=tuple(w),
    )


def _module_row_final_results(ids: set[int], tc: ObservatoryTermContext) -> ObservatoryModulePreviewRow:
    from apps.final_results.models import FinalResultsOffering

    if not ids:
        return ObservatoryModulePreviewRow(
            module_label="Final Results (Grade Analysis)",
            term_support_level="unavailable",
            scope_support_level="course_based",
            total_rows_in_scope=0,
            rows_matching_term=0,
            rows_missing_term=0,
            notes="No courses in preview cohort.",
            warning_codes=(WARN_SCOPE_EMPTY_COURSE_SET,),
        )
    qs = FinalResultsOffering.objects.filter(course_id__in=ids)
    total = qs.count()
    if tc.is_all_time:
        return ObservatoryModulePreviewRow(
            module_label="Final Results (Grade Analysis)",
            term_support_level="partial",
            scope_support_level="course_based",
            total_rows_in_scope=total,
            rows_matching_term=total,
            rows_missing_term=0,
            notes="All-time preview: term filter not applied to row match counts.",
            warning_codes=(),
        )
    if not tc.normalized_academic_year or not tc.normalized_semester:
        return ObservatoryModulePreviewRow(
            module_label="Final Results (Grade Analysis)",
            term_support_level="partial",
            scope_support_level="course_based",
            total_rows_in_scope=total,
            rows_matching_term=0,
            rows_missing_term=total,
            notes="Partial term context.",
            warning_codes=tuple(tc.warnings),
        )
    rows = list(qs.values("academic_year", "semester")[:_ROW_CAP])
    match = sum(1 for r in rows if _doc_matches_term(r["academic_year"] or "", r["semester"] or "", tc))
    missing = max(0, total - match)
    w = [WARN_PREVIEW_ROW_COUNT_CAPPED] if total > _ROW_CAP else []
    return ObservatoryModulePreviewRow(
        module_label="Final Results (Grade Analysis)",
        term_support_level="exact",
        scope_support_level="course_based",
        total_rows_in_scope=total,
        rows_matching_term=match,
        rows_missing_term=missing,
        notes="Offering rows carry academic_year and semester strings.",
        warning_codes=tuple(w),
    )


def _module_row_advising(codes: set[str], tc: ObservatoryTermContext) -> ObservatoryModulePreviewRow:
    from apps.advising.models import StudentCurrentRegistration

    if not codes:
        return ObservatoryModulePreviewRow(
            module_label="Advising (current registration)",
            term_support_level="partial",
            scope_support_level="course_based",
            total_rows_in_scope=0,
            rows_matching_term=0,
            rows_missing_term=0,
            notes="No registration rows in preview course code set.",
            warning_codes=(WARN_SCOPE_EMPTY_COURSE_SET,),
        )
    qs = StudentCurrentRegistration.objects.filter(course_code__in=codes)
    total = qs.count()
    if tc.is_all_time:
        return ObservatoryModulePreviewRow(
            module_label="Advising (current registration)",
            term_support_level="partial",
            scope_support_level="course_based",
            total_rows_in_scope=total,
            rows_matching_term=total,
            rows_missing_term=0,
            notes="All-time preview: term filter not applied to registration rows.",
            warning_codes=(),
        )
    rows = list(qs.values("term_label")[:_ROW_CAP])
    match = 0
    for r in rows:
        tl = r.get("term_label") or ""
        hint = normalize_advising_term_label(tl)
        if hint.catalog_normalized_label and tc.canonical_term_label:
            if normalize_term_label(tc.canonical_term_label) == hint.catalog_normalized_label:
                match += 1
        elif tc.normalized_academic_year and tc.normalized_semester and tl:
            if tc.normalized_academic_year[:4] in tl:
                match += 1
    missing = max(0, total - match)
    w = [WARN_PREVIEW_ROW_COUNT_CAPPED] if total > _ROW_CAP else []
    return ObservatoryModulePreviewRow(
        module_label="Advising (current registration)",
        term_support_level="partial",
        scope_support_level="course_based",
        total_rows_in_scope=total,
        rows_matching_term=match,
        rows_missing_term=missing,
        notes="Timetable term_label is only loosely aligned to Observatory canonical labels; counts are indicative.",
        warning_codes=tuple(w),
    )


def _module_row_certificates(scope: LeadershipCourseScope, tc: ObservatoryTermContext) -> ObservatoryModulePreviewRow:
    qs = _certificate_qs(scope)
    total = qs.count()
    if scope.scope_type == LeadershipScopeType.BRANCH:
        return ObservatoryModulePreviewRow(
            module_label="Certificates & Recognition",
            term_support_level="unavailable",
            scope_support_level="unavailable",
            total_rows_in_scope=0,
            rows_matching_term=0,
            rows_missing_term=0,
            notes="Branch-wide certificate cohort is not encoded on CertificateRequest rows today.",
            warning_codes=(WARN_PREVIEW_CERT_BRANCH_UNAVAILABLE,),
        )

    if scope.scope_type == LeadershipScopeType.SPECIALIZATION:
        return ObservatoryModulePreviewRow(
            module_label="Certificates & Recognition",
            term_support_level="partial",
            scope_support_level="unavailable",
            total_rows_in_scope=0,
            rows_matching_term=0,
            rows_missing_term=0,
            notes="Certificate requests are not keyed to catalog specialization in this preview.",
            warning_codes=(WARN_PREVIEW_CERT_SPECIALIZATION_UNAVAILABLE,),
        )

    if tc.is_all_time:
        return ObservatoryModulePreviewRow(
            module_label="Certificates & Recognition",
            term_support_level="partial",
            scope_support_level="course_based"
            if scope.scope_type == LeadershipScopeType.GLOBAL
            else "snapshot_based",
            total_rows_in_scope=total,
            rows_matching_term=total,
            rows_missing_term=0,
            notes="All-time preview: term filter not applied to certificate rows.",
            warning_codes=(),
        )
    if not tc.normalized_academic_year or not tc.normalized_semester:
        return ObservatoryModulePreviewRow(
            module_label="Certificates & Recognition",
            term_support_level="partial",
            scope_support_level="course_based"
            if scope.scope_type == LeadershipScopeType.GLOBAL
            else "snapshot_based",
            total_rows_in_scope=total,
            rows_matching_term=0,
            rows_missing_term=total,
            notes="Partial term context.",
            warning_codes=tuple(tc.warnings),
        )
    sem_variants = _certificate_semester_db_variants(tc.normalized_semester)
    q = Q(academic_year__iexact=tc.normalized_academic_year)
    if (tc.academic_year or "").strip():
        q |= Q(academic_year__iexact=tc.academic_year.strip())
    q_sem = Q()
    for s in sem_variants:
        q_sem |= Q(semester__iexact=s)
    matched = qs.filter(q & q_sem).count()
    missing = max(0, total - matched)
    return ObservatoryModulePreviewRow(
        module_label="Certificates & Recognition",
        term_support_level="exact",
        scope_support_level="course_based"
        if scope.scope_type == LeadershipScopeType.GLOBAL
        else "snapshot_based",
        total_rows_in_scope=total,
        rows_matching_term=matched,
        rows_missing_term=missing,
        notes="Matched on academic_year and certificate semester enum / label variants.",
        warning_codes=(),
    )


def _module_row_academic_ops(scope: LeadershipCourseScope, tc: ObservatoryTermContext) -> ObservatoryModulePreviewRow:
    from apps.academic_operations.models import OperationsTask

    qs = _operations_tasks_qs(scope)
    total = qs.count()
    if tc.is_all_time:
        return ObservatoryModulePreviewRow(
            module_label="Academic Operations",
            term_support_level="unavailable",
            scope_support_level="partial",
            total_rows_in_scope=total,
            rows_matching_term=total,
            rows_missing_term=0,
            notes="Tasks have no standard academic year field; all-time preview shows operational row volume only.",
            warning_codes=(),
        )
    meta_hits = 0
    for t in qs[:_ROW_CAP]:
        meta = getattr(t, "generation_metadata_json", None) or {}
        if not isinstance(meta, dict):
            continue
        lbl = (meta.get("academic_term_label") or "").strip()
        if not lbl:
            continue
        if tc.canonical_term_label and normalize_term_label(lbl) == normalize_term_label(tc.canonical_term_label):
            meta_hits += 1
        elif tc.normalized_academic_year and tc.normalized_academic_year[:4] in lbl:
            meta_hits += 1
    missing = max(0, total - meta_hits)
    w = [WARN_PREVIEW_ROW_COUNT_CAPPED] if total > _ROW_CAP else []
    return ObservatoryModulePreviewRow(
        module_label="Academic Operations",
        term_support_level="partial",
        scope_support_level="partial",
        total_rows_in_scope=total,
        rows_matching_term=meta_hits,
        rows_missing_term=missing,
        notes="Term alignment uses generation_metadata_json.academic_term_label only when present.",
        warning_codes=tuple(w),
    )


def build_filter_preview_value_options(scope_type: str, option_lists: Mapping[str, Any]) -> list[dict[str, str]]:
    """Build ``{v, label}`` rows for the scope-value dropdown for the current scope type."""
    st = (scope_type or "GLOBAL").strip().upper()
    if st == "GLOBAL":
        return []
    if st == "BRANCH":
        return [{"v": b, "label": b} for b in option_lists.get("branch_choices", [])]
    if st == "DEPARTMENT":
        return [{"v": d, "label": d} for d in option_lists.get("department_choices", [])]
    if st == "UNIT":
        return [{"v": u, "label": u} for u in option_lists.get("unit_choices", [])]
    if st == "SPECIALIZATION":
        return [{"v": s, "label": s} for s in option_lists.get("specialization_choices", [])]
    return []


def get_filter_preview_option_lists() -> dict[str, Any]:
    """Distinct picklist values from catalog and common workflow tables (capped)."""
    from apps.cdp_builder.models import CDPDocument
    from apps.certificates.models import CertificateRequest
    from apps.exam_moderation.models import ExamModerationRequest
    from apps.final_results.models import FinalResultsOffering

    years: set[str] = set()
    for model in (CDPDocument, ExamModerationRequest, FinalResultsOffering, CertificateRequest):
        for y in model.objects.exclude(academic_year="").values_list("academic_year", flat=True).distinct()[:80]:
            if y:
                years.add(str(y).strip())
    ay_choices = sorted(years, key=lambda s: s.lower())[:40]

    dept = sorted(
        {d.strip() for d in Course.objects.filter(active=True).values_list("department", flat=True) if d},
        key=lambda s: s.lower(),
    )[:60]
    unit = sorted(
        {u.strip() for u in Course.objects.filter(active=True).values_list("unit", flat=True) if u},
        key=lambda s: s.lower(),
    )[:60]
    spec = sorted(
        {s.strip() for s in Course.objects.filter(active=True).values_list("specialization", flat=True) if s},
        key=lambda s: s.lower(),
    )[:60]
    branches = sorted({b for b in Course.objects.filter(active=True).values_list("branch", flat=True) if b})

    semester_choices = [
        "",
        "Fall",
        "Spring",
        "Summer",
        "S1",
        "S2",
        "S3",
        "Semester 1",
        "Semester 2",
        "Semester 3",
        "SEMESTER_1",
        "SEMESTER_2",
        "SUMMER",
    ]
    scope_type_choices = [
        ("GLOBAL", "Global"),
        ("BRANCH", "Branch"),
        ("DEPARTMENT", "Department"),
        ("UNIT", "Unit"),
        ("SPECIALIZATION", "Specialization"),
    ]
    return {
        "academic_year_choices": ay_choices,
        "department_choices": dept,
        "unit_choices": unit,
        "specialization_choices": spec,
        "branch_choices": branches,
        "semester_choices": semester_choices,
        "scope_type_choices": scope_type_choices,
    }


def build_observatory_filter_preview(get_params: Mapping[str, Any]) -> ObservatoryFilterPreview:
    term = build_preview_term_context(get_params)
    scope = build_preview_leadership_scope(get_params)
    fc = ObservatoryFilterContext.from_leadership_scope(scope, term)

    codes = set(scope.course_codes)
    ids = set(scope.course_ids)
    sample = tuple(sorted(codes)[:12])
    count = len(codes)

    rows: list[ObservatoryModulePreviewRow] = [
        _module_row_cdp(codes, term),
        _module_row_exam(codes, term),
        _module_row_course_audit(ids, term),
        _module_row_final_results(ids, term),
        _module_row_advising(codes, term),
        _module_row_certificates(scope, term),
        _module_row_academic_ops(scope, term),
    ]

    warn = list(fc.warnings)
    warn.extend(term.warnings)
    for row in rows:
        warn.extend(row.warning_codes)
    return ObservatoryFilterPreview(
        term_context=term,
        filter_context=fc,
        selected_course_count=count,
        selected_course_codes_sample=sample,
        selected_scope_label=scope.display_label,
        module_rows=rows,
        warnings=tuple(sorted(dict.fromkeys(warn))),
    )


def observatory_preview_filters_active(get_params: Mapping[str, Any]) -> bool:
    """
    True when GET preview parameters are non-default (term window and/or non-global scope).

    Used to decide whether to compute the optional filtered measurement preview (Phase 4D).
    """
    if _get_str(get_params, PREVIEW_ACADEMIC_YEAR) or _get_str(get_params, PREVIEW_SEMESTER):
        return True
    st = (_get_str(get_params, PREVIEW_SCOPE_TYPE) or "GLOBAL").strip().upper()
    if st != "GLOBAL":
        return True
    if _get_str(get_params, PREVIEW_SCOPE_VALUE).strip():
        return True
    return False
