"""
Footer placeholder context for Exam Moderation DOCX exports (EM-R3).

Prepares {{ footer_* }} keys for ToS, Moderation Form, and exam forms DOCX
generation. Templates are unchanged in this phase; placeholders are available
when official footer tokens are added to template files.

Fallback policy (provisional until HoU confirms exact footer grammar):
- Institution code: UTAS
- Branch code: mapped from creator StaffProfile.branch (Muscat -> MCT); else MCT
- Unit code: req.unit when 2-6 alphanumeric chars; else ENG/APS heuristics; default APS
- Department code: initials from catalog/source department name; default ApChe
- Report code: caller-supplied per export (TOS, EMF, EXM, ...)
"""

from __future__ import annotations

from django.utils import timezone

from apps.catalog.models import Course

from .models import ExamModerationRequest

DEFAULT_FOOTER_UNIT_CODE = "APS"
DEFAULT_FOOTER_DEPARTMENT_CODE = "ApChe"

_BRANCH_FOOTER_CODES = {
    "Muscat": "MCT",
    "Sohar": "SOH",
    "Shinas": "SHN",
    "Nizwa": "NIZ",
    "Musannah": "MSN",
    "Rustaq": "RST",
    "Salalah": "SLH",
    "Sur": "SUR",
    "Ibra": "IBR",
    "Ibri": "IBR",
    "Musandam": "MSD",
}


def _academic_year_bounds(academic_year: str) -> tuple[int | None, int | None]:
    raw = (academic_year or "").strip()
    if "-" not in raw:
        return (None, None)
    left, right = raw.split("-", 1)
    try:
        start_year = int(left)
        right_val = int(right)
    except ValueError:
        return (None, None)
    if right_val < 100:
        end_year = (start_year // 100) * 100 + right_val
    else:
        end_year = right_val
    return (start_year, end_year)


def _derive_semester_parts(semester_value: str, academic_year: str) -> tuple[str, str, str]:
    raw = (semester_value or "").strip().casefold()
    start_year, end_year = _academic_year_bounds(academic_year)

    def spring_period() -> str:
        if end_year is not None:
            return f"Feb-{end_year} to Jul-{end_year}"
        return "Feb to July"

    def fall_period() -> str:
        if start_year is not None and end_year is not None:
            return f"Sept-{start_year} to Jan-{end_year}"
        return "Sept to Jan"

    if raw in {"2", "spring", "2-spring", "spring-2", "s2", "sem2", "sem 2"}:
        return ("2", "2-Spring", spring_period())
    if raw in {"1", "fall", "1-fall", "fall-1", "s1", "sem1", "sem 1"}:
        return ("1", "1-Fall", fall_period())

    if not raw:
        month = timezone.localdate().month
        if 2 <= month <= 7:
            return ("2", "2-Spring", spring_period())
        return ("1", "1-Fall", fall_period())

    if "spring" in raw:
        return ("2", "2-Spring", spring_period())
    if "fall" in raw:
        return ("1", "1-Fall", fall_period())
    if raw.isdigit():
        return (raw, f"{raw}-Semester", "")
    return (str(semester_value).strip(), "", "")


def resolve_moderation_branch(req: ExamModerationRequest) -> str:
    """Creator campus/branch from StaffProfile.branch (canonical value, not display label)."""
    profile = getattr(req.created_by, "staff_profile", None)
    if profile and getattr(profile, "branch", None):
        return (profile.branch or "").strip()
    return ""


def resolve_moderation_department_name(req: ExamModerationRequest) -> str:
    if getattr(req, "source_course_id", None):
        try:
            dept = (req.source_course.department or "").strip()
            if dept:
                return dept
        except Exception:
            pass
    code = (req.course_code or "").strip()
    if code:
        try:
            return (
                Course.objects.filter(code=code).values_list("department", flat=True).first() or ""
            ).strip()
        except Exception:
            pass
    return ""


def _footer_branch_code(branch: str) -> str:
    cleaned = (branch or "").strip()
    if not cleaned:
        return "MCT"
    return _BRANCH_FOOTER_CODES.get(
        cleaned,
        "".join(ch for ch in cleaned if ch.isalnum())[:3].upper() or "MCT",
    )


def _footer_department_code(department: str) -> str:
    if not (department or "").strip():
        return DEFAULT_FOOTER_DEPARTMENT_CODE
    words = [w for w in department.replace("&", " and ").replace(",", " ").split() if w]
    if not words:
        return DEFAULT_FOOTER_DEPARTMENT_CODE
    if len(words) == 1:
        token = words[0][:5]
    else:
        token = "".join(word[0] for word in words[:4])
        if len(token) < 3:
            token = "".join(words)[:5]
    return token[:5] or DEFAULT_FOOTER_DEPARTMENT_CODE


def _footer_unit_code(req: ExamModerationRequest) -> str:
    unit = (req.unit or "").strip()
    if unit and unit.isalnum() and 2 <= len(unit) <= 6:
        return unit.upper()
    lowered = unit.casefold()
    if "applied" in lowered:
        return "APS"
    if "engineering" in lowered:
        return "ENG"
    return DEFAULT_FOOTER_UNIT_CODE


def _footer_academic_year_token(academic_year: str) -> str:
    start_year, end_year = _academic_year_bounds(academic_year)
    if start_year is None or end_year is None:
        raw = (academic_year or "").strip()
        return f"AY{raw}" if raw else "AY"
    return f"AY{start_year}\u2013{end_year}"


def _footer_semester_token(semester_value: str) -> str:
    sem_no, sem_label, _period = _derive_semester_parts(semester_value, "")
    if sem_no:
        return f"Sem{sem_no}"
    label = (sem_label or semester_value or "").strip()
    if label:
        return "".join(ch for ch in label if ch.isalnum())[:8] or "Sem"
    return "Sem"


def _footer_effective_date_label(semester_value: str, academic_year: str) -> str:
    _sem_no, sem_label, _period = _derive_semester_parts(semester_value, academic_year)
    year_token = _footer_academic_year_token(academic_year)
    season = (sem_label or semester_value or "Semester").strip()
    if "-" in season:
        season = season.split("-", 1)[-1].strip()
    return f"{season.upper()} {year_token}" if season else year_token


def _footer_generated_date() -> str:
    try:
        return timezone.localdate().strftime("%-m/%-d/%Y")
    except ValueError:
        return timezone.localdate().strftime("%m/%d/%Y")


def build_exam_moderation_footer_context(
    req: ExamModerationRequest,
    *,
    report_code: str,
) -> dict[str, str]:
    """
    Compose footer placeholder values for an Exam Moderation DOCX export.

    report_code examples: TOS, EMF (moderation form), EXM (exam forms bundle).
    """
    branch = resolve_moderation_branch(req)
    course_code = (req.course_code or "").strip()
    branch_code = _footer_branch_code(branch)
    unit_code = _footer_unit_code(req)
    department_code = _footer_department_code(resolve_moderation_department_name(req))
    semester_code = _footer_semester_token(req.semester or "")
    academic_year_token = _footer_academic_year_token(req.academic_year or "")
    report = (report_code or "").strip().upper() or "EM"
    document_code = "_".join(
        part
        for part in (
            "UTAS",
            branch_code,
            unit_code,
            department_code,
            course_code,
            report,
            semester_code,
            academic_year_token,
        )
        if part
    )
    effective_date = _footer_effective_date_label(req.semester or "", req.academic_year or "")
    generated_date = _footer_generated_date()
    footer_full_text = f"{document_code}    Effective Date: {effective_date}    {generated_date}"
    return {
        "footer_institution_code": "UTAS",
        "footer_branch_code": branch_code,
        "footer_unit_code": unit_code,
        "footer_department_code": department_code,
        "footer_course_code": course_code,
        "footer_report_code": report,
        "footer_semester_code": semester_code,
        "footer_academic_year": academic_year_token,
        "footer_effective_date": effective_date,
        "footer_generated_date": generated_date,
        "footer_document_code": document_code,
        "footer_full_text": footer_full_text,
    }
