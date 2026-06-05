"""
Parse `course details - EECEU.xlsx` (EECE curriculum workbook).

Used by compare_workbook_catalog, sync_eece_prerequisites_from_workbook, and
seed_eece_curriculum_plans.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import openpyxl
except ImportError:
    openpyxl = None

CODE_RE = re.compile(r"[A-Z]{2,8}\d{3,5}")
FULL_CODE_RE = re.compile(r"^[A-Z]{2,8}\d{3,5}$")

# Typos / aliases: workbook code -> catalog Course.code
PREREQ_CODE_FIXES: dict[str, str] = {
    "EGC04130": "EGCO4130",
    "MATH1200": "MATH1202",
    # Legacy transcript/workbook code; official CE Calculus II is MATH2110 (see projection_engine aliases).
    "MATH2100": "MATH2110",
}

# Sheet key in workbook -> advising specialization (must match staff_org / CurriculumPlan)
SHEET_TO_SPECIALIZATION: dict[str, str] = {
    "EP": "Electrical Engineering",
    "EC": "Electronics and Communication Engineering",
    "COMP": "Computer Engineering",
}


def _norm_course_code_cell(cell: Any) -> str | None:
    if cell is None:
        return None
    t = str(cell).strip().upper().replace(" ", "")
    if FULL_CODE_RE.match(t):
        return t
    return None


def _cell_str(row: tuple, idx: int) -> str:
    if len(row) <= idx or row[idx] is None:
        return ""
    return str(row[idx]).strip()


@dataclass
class WorkbookCourseInfo:
    title: str
    study_level: str
    credit_hours: int | None
    hours_theory: int | None
    hours_practical: int | None
    tutorial_hours: int | None
    passing_grade: int | None
    prereq_code: str
    coreq_code: str
    prereq_course_name: str


def load_workbook_courses(path: Path) -> tuple[dict[str, WorkbookCourseInfo], dict[str, set[str]]]:
    """
    First occurrence of each course code (sheet order: workbook sheetnames order)
    wins for title, study level (from the most recent ``Study Level`` header row in
    that sheet), hours, passing grade, and prerequisite columns.
    """
    if openpyxl is None:
        raise RuntimeError("openpyxl is required. Install with: pip install openpyxl")
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    code_to_info: dict[str, WorkbookCourseInfo] = {}
    per_sheet: dict[str, set[str]] = {}
    try:
        for name in wb.sheetnames:
            sheet_codes: set[str] = set()
            study_level = ""
            for row in wb[name].iter_rows(values_only=True):
                if not row or row[0] is None:
                    continue
                c0 = str(row[0]).strip()
                if c0.startswith("Study Level"):
                    study_level = _cell_str(row, 1).strip()
                    continue
                if c0.startswith("Semester"):
                    continue
                code = _norm_course_code_cell(row[0])
                if not code:
                    continue
                sheet_codes.add(code)
                if code not in code_to_info:
                    # EECE workbook columns (0-based): 0 code, 1 title, 3 credit hours,
                    # 4 theory, 5 practical, 6 tutorial, 7 passing grade,
                    # 8 prereq code, 9 coreq code, 10 prereq name.
                    def _int_or_none(v: Any) -> int | None:
                        if v in ("", None):
                            return None
                        try:
                            return int(float(str(v).strip()))
                        except Exception:
                            return None
                    code_to_info[code] = WorkbookCourseInfo(
                        title=_cell_str(row, 1),
                        study_level=study_level,
                        credit_hours=_int_or_none(row[3] if len(row) > 3 else None),
                        hours_theory=_int_or_none(row[4] if len(row) > 4 else None),
                        hours_practical=_int_or_none(row[5] if len(row) > 5 else None),
                        tutorial_hours=_int_or_none(row[6] if len(row) > 6 else None),
                        passing_grade=_int_or_none(row[7] if len(row) > 7 else None),
                        prereq_code=_cell_str(row, 8),
                        coreq_code=_cell_str(row, 9),
                        prereq_course_name=_cell_str(row, 10),
                    )
            per_sheet[name] = sheet_codes
    finally:
        wb.close()
    return code_to_info, per_sheet


def parse_prerequisite_codes(prereq_raw: str, coreq_raw: str) -> list[str]:
    """
    Returns catalog course codes to attach as Course.prerequisites (M2M).
    Picks up multiple codes from 'CODE and CODE' in the prerequisite column and
    single codes in the co-requisite column. Skips NONE / empty.
    """
    out: list[str] = []
    seen: set[str] = set()

    def add_code(raw: str) -> None:
        if not raw or str(raw).strip().upper() in ("NONE", ""):
            return
        s = str(raw).strip()
        for part in re.split(r"\s+and\s+", s, flags=re.IGNORECASE):
            part_nospace = part.upper().replace(" ", "")
            for m in CODE_RE.finditer(part_nospace):
                c = m.group(0)
                c = PREREQ_CODE_FIXES.get(c, c)
                if c not in seen:
                    seen.add(c)
                    out.append(c)

    add_code(prereq_raw)
    add_code(coreq_raw)
    return out


@dataclass
class CurriculumRow:
    sheet: str
    code: str
    title: str
    course_type_name: str
    study_level: str
    semester: str
    credit_hours: int | None
    prerequisite_code: str
    corequisite_code: str


def normalize_course_type_name(raw: str) -> str:
    """Workbook-facing normalization: collapse whitespace, preserve casing as provided."""
    return " ".join(str(raw or "").strip().split())


# EECE workbook layout: the Course Type column sometimes repeats a single label (e.g.
# "Department Elective I") for every elective slot; semester + level disambiguate the
# intended II/III labels on Bachelor rows. These strings must match CurriculumPlanCourse.COURSE_TYPE_*.
WB_DEPT_ELECTIVE_I = "Department Elective I"
WB_DEPT_ELECTIVE_II = "Department Elective II"
WB_DEPT_ELECTIVE_III = "Department Elective III"
WB_UNIVERSITY = "University"
WB_UNIVERSITY_ELECTIVE = "University Elective"

LEVEL_BUCKET_DSY = "Diploma Second Year"
LEVEL_BUCKET_BACHELOR = "Bachelor"

SEM_KEY_1 = "SEM1"
SEM_KEY_2 = "SEM2"


def canonical_workbook_course_type_name(raw: str) -> str:
    """
    Normalize workbook Course Type Name into the canonical registrar-facing taxonomy strings.

    Excel exports often uppercase labels; the authoritative stored values are title-cased workbook labels.
    """
    key = " ".join(str(raw or "").strip().upper().split())
    mapping = {
        "UNIVERSITY": "University",
        "COLLEGE": "College",
        "DEPARTMENT": "Department",
        "DEPARTMENT ELECTIVE I": "Department Elective I",
        "DEPARTMENT ELECTIVE II": "Department Elective II",
        "DEPARTMENT ELECTIVE III": "Department Elective III",
        "UNIVERSITY ELECTIVE": "University Elective",
    }
    if key in mapping:
        return mapping[key]
    # Preserve workbook-provided casing/spacing when not one of the canonical seven labels.
    return normalize_course_type_name(raw)


def effective_workbook_course_type_name(
    r: CurriculumRow,
    *,
    level_bucket: str,
    sem_key: str,
) -> str:
    """
    Resolve workbook-facing Course Type Name for persistence on CurriculumPlanCourse.

    The Excel sheet often lists ``Department Elective I`` for multiple Bachelor elective rows; EECE
    workbook semantics tie **II** to Semester 1 and **III** to Semester 2 at Bachelor level, while
    Advanced Diploma Semester 2 keeps **I**. Diploma Second Year rows that carry ``University`` in the
    sheet but use university-elective course codes (UNCS/UNPR/UNGL/…) are stored as **University Elective**.

    Explicit workbook labels (e.g. ``Department Elective II``) are left unchanged.
    """
    base = (r.course_type_name or "").strip()
    base_norm = " ".join(base.upper().split())
    code = (r.code or "").strip().upper()
    lb = (level_bucket or "").strip()

    if base_norm in {"DEPARTMENT ELECTIVE I", "DEPARTMENT ELECTIVE"}:
        if lb == LEVEL_BUCKET_BACHELOR and sem_key == SEM_KEY_1:
            return WB_DEPT_ELECTIVE_II
        if lb == LEVEL_BUCKET_BACHELOR and sem_key == SEM_KEY_2:
            return WB_DEPT_ELECTIVE_III
        return WB_DEPT_ELECTIVE_I

    if lb == LEVEL_BUCKET_DSY and base_norm == "UNIVERSITY":
        if code.startswith(("UNCS", "UNPR", "UNGL", "UNHU", "UNSS")):
            return WB_UNIVERSITY_ELECTIVE

    return base


def _int_or_none(v: Any) -> int | None:
    if v in ("", None):
        return None
    try:
        return int(float(str(v).strip()))
    except Exception:
        return None


def normalize_semester_in_level(raw: str) -> str:
    """
    Normalize workbook 'Semester' header into SEM1/SEM2 (best-effort).
    Examples seen: 'Semester 1', 'Semester 2', 'Sem 1', 'Sem 2', '1', '2'.
    """
    t = " ".join(str(raw or "").strip().upper().split())
    if not t:
        return ""
    if t in {"1", "SEM1", "SEMESTER 1", "SEM 1"}:
        return "SEM1"
    if t in {"2", "SEM2", "SEMESTER 2", "SEM 2"}:
        return "SEM2"
    if "SEMESTER 1" in t or "SEM 1" in t:
        return "SEM1"
    if "SEMESTER 2" in t or "SEM 2" in t:
        return "SEM2"
    if t in {"FALL", "AUTUMN"}:
        return "SEM1"
    if t in {"SPRING"}:
        return "SEM2"
    return ""


def canonical_level_bucket_from_workbook_study_level(study_level: str) -> str:
    """
    Map workbook ``Study Level`` header text to the strict advising curriculum buckets.

    This is intentionally an explicit translation table (not inference): only known workbook
    spellings are mapped; unknown values are returned verbatim (caller may validate).
    """
    raw = " ".join(str(study_level or "").strip().split())
    if not raw:
        return ""
    key = raw.upper()
    mapping: dict[str, str] = {
        # Canonical workbook labels (also accepted if already normalized)
        "DIPLOMA FIRST YEAR": "Diploma First Year",
        "DIPLOMA SECOND YEAR": "Diploma Second Year",
        "ADVANCED DIPLOMA": "Advanced Diploma",
        "BACHELOR": "Bachelor",
        # Common EECE workbook spellings observed in imports
        "DIPLOMA FIRST YEAR (DFY)": "Diploma First Year",
        "DIPLOMA SECOND YEAR (DSY)": "Diploma Second Year",
    }
    return mapping.get(key, raw)


def course_type_category_for_name(raw_name: str, *, course_code: str = "") -> str:
    """
    Internal, controlled category derived from workbook Course Type Name.
    Intentionally keeps distinctions like:
    - University vs University Elective
    - Department Elective II vs III (still same category but name remains distinct)
    """
    name = " ".join(str(raw_name or "").strip().upper().split())
    code = (course_code or "").strip().upper()
    if code.startswith("UNEN"):
        return "ENGLISH"
    if not name:
        return ""
    if "UNIVERSITY ELECTIVE" in name:
        return "UNIVERSITY_ELECTIVE"
    if "DEPARTMENT ELECTIVE" in name:
        return "DEPARTMENT_ELECTIVE"
    if "ELECTIVE" in name:
        return "OTHER_ELECTIVE"
    if "UNIVERSITY" in name:
        return "UNIVERSITY"
    if "COLLEGE" in name:
        return "COLLEGE"
    if "DEPARTMENT" in name:
        return "DEPARTMENT"
    return "OTHER"


def iter_curriculum_rows_for_sheet(ws, sheet_name: str) -> list[CurriculumRow]:
    """Ordered course rows from one worksheet (state: study level + semester headers)."""
    study_level = ""
    semester = ""
    rows: list[CurriculumRow] = []
    for row in ws.iter_rows(values_only=True):
        if not row or row[0] is None:
            continue
        c0 = str(row[0]).strip()
        if c0.startswith("Study Level"):
            study_level = _cell_str(row, 1)
            continue
        if c0.startswith("Semester"):
            semester = _cell_str(row, 1)
            # Many sheets put the full label in column A ("Semester 1") with column B empty.
            if not semester:
                semester = re.sub(r"(?i)^\s*semester\s*", "", c0).strip()
            continue
        code = _norm_course_code_cell(row[0])
        if not code:
            continue
        code = PREREQ_CODE_FIXES.get(code, code)
        rows.append(
            CurriculumRow(
                sheet=sheet_name,
                code=code,
                title=_cell_str(row, 1),
                course_type_name=canonical_workbook_course_type_name(_cell_str(row, 2)),
                study_level=study_level.strip(),
                semester=semester.strip(),
                credit_hours=_int_or_none(row[3] if len(row) > 3 else None),
                prerequisite_code=_cell_str(row, 8),
                corequisite_code=_cell_str(row, 9),
            )
        )
    return rows


def build_plan_row_sequence(wb, main_sheet: str) -> list[CurriculumRow]:
    """DFY rows first, then rows from EP / EC / COMP (main_sheet)."""
    order: list[CurriculumRow] = []
    for name in ("DFY", main_sheet):
        if name not in wb.sheetnames:
            continue
        order.extend(iter_curriculum_rows_for_sheet(wb[name], name))
    return order


def level_bucket_for_row(r: CurriculumRow) -> str:
    """Canonical strict level bucket derived from workbook Study Level header (explicit mapping)."""
    mapped = canonical_level_bucket_from_workbook_study_level(r.study_level)
    return (mapped or "").strip()[:64]


def default_workbook_path(base: Path) -> Path:
    return base / "course details - EECEU.xlsx"
