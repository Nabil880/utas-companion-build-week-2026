from __future__ import annotations

from django.db import migrations


ALLOWED_COURSE_TYPE_NAMES = {
    "University",
    "College",
    "Department",
    "Department Elective I",
    "Department Elective II",
    "Department Elective III",
    "University Elective",
}

ALLOWED_LEVEL_BUCKETS = {
    "Diploma First Year",
    "Diploma Second Year",
    "Advanced Diploma",
    "Bachelor",
}


def _coerce_course_type_name(raw: str, *, requirement_type: str = "", course_code: str = "") -> str:
    """
    Coerce legacy/dirty values into strict workbook taxonomy (best-effort).
    This is a data cleanup migration for rules-first UI; it does not attempt to perfectly
    recover elective numbering when legacy data did not store it.
    """
    t = " ".join(str(raw or "").strip().split())
    if t in ALLOWED_COURSE_TYPE_NAMES:
        return t

    rt = (requirement_type or "").strip().upper()
    code = (course_code or "").strip().upper().replace(" ", "")

    # Prefer requirement_type when present.
    if rt in {"FOUNDATION", "COLLEGE"}:
        return "College"
    if rt in {"DEPARTMENT", "SPECIALIZATION"}:
        return "Department"
    if rt in {"SUPPORT"}:
        return "University"
    if rt in {"ELECTIVE"}:
        # Legacy elective had no numbering; default to Dept Elective I unless code hints at University.
        if code.startswith("UN"):
            return "University Elective"
        return "Department Elective I"
    if rt in {"ENGLISH"}:
        # Workbook taxonomy doesn't include English; treat as University for rules-first consistency.
        return "University"

    upper = t.upper()
    if "UNIVERSITY ELECTIVE" in upper:
        return "University Elective"
    if "DEPARTMENT ELECTIVE II" in upper:
        return "Department Elective II"
    if "DEPARTMENT ELECTIVE III" in upper:
        return "Department Elective III"
    if "DEPARTMENT ELECTIVE" in upper:
        return "Department Elective I"
    if "COLLEGE" in upper:
        return "College"
    if "DEPARTMENT" in upper:
        return "Department"
    if "UNIVERSITY" in upper:
        return "University"

    # Default fallback.
    return "Department"


def _coerce_level_bucket(raw: str) -> str:
    t = " ".join(str(raw or "").strip().split())
    if t in ALLOWED_LEVEL_BUCKETS:
        return t
    upper = t.upper()
    if upper in {"DFY", "DIPLOMA FIRST YEAR", "DIPLOMA 1", "DIPLOMA YEAR 1", "DIPLOMA YEAR1"}:
        return "Diploma First Year"
    if upper in {"DSY", "DIPLOMA SECOND YEAR", "DIPLOMA 2", "DIPLOMA YEAR 2", "DIPLOMA YEAR2"}:
        return "Diploma Second Year"
    if upper in {"ADVANCED DIPLOMA", "AD"}:
        return "Advanced Diploma"
    if upper in {"BACHELOR", "BSC", "B. SC", "BSC."}:
        return "Bachelor"
    if upper == "DIPLOMA":
        # Ambiguous in legacy data; choose DFY as a safe default for editing.
        return "Diploma First Year"
    return t or "Diploma First Year"


def _derive_requirement_type(course_type_name: str, course_code: str = "") -> str:
    ctn = " ".join(str(course_type_name or "").strip().upper().split())
    code = (course_code or "").strip().upper().replace(" ", "")
    if not ctn and code.startswith("UNEN"):
        return "ENGLISH"
    if ctn in {
        "UNIVERSITY ELECTIVE",
        "DEPARTMENT ELECTIVE I",
        "DEPARTMENT ELECTIVE II",
        "DEPARTMENT ELECTIVE III",
    }:
        return "ELECTIVE"
    if ctn == "COLLEGE":
        return "FOUNDATION"
    if ctn == "UNIVERSITY":
        return "SUPPORT"
    if ctn == "DEPARTMENT":
        return "SPECIALIZATION"
    if not ctn and code.startswith("UN"):
        return "SUPPORT"
    return "SPECIALIZATION"


def _derive_course_type_category(course_type_name: str, course_code: str = "") -> str:
    ctn = " ".join(str(course_type_name or "").strip().upper().split())
    code = (course_code or "").strip().upper().replace(" ", "")
    if not ctn and code.startswith("UNEN"):
        return "ENGLISH"
    if ctn == "UNIVERSITY":
        return "UNIVERSITY"
    if ctn == "COLLEGE":
        return "COLLEGE"
    if ctn == "DEPARTMENT":
        return "DEPARTMENT"
    if ctn.startswith("DEPARTMENT ELECTIVE"):
        return "DEPARTMENT_ELECTIVE"
    if ctn == "UNIVERSITY ELECTIVE":
        return "UNIVERSITY_ELECTIVE"
    return "OTHER"


def forwards(apps, schema_editor):
    CPC = apps.get_model("advising", "CurriculumPlanCourse")
    for pc in CPC.objects.all().only("id", "course_type_name", "requirement_type", "level_bucket", "planned_course_code", "course_id").iterator():
        code = (pc.planned_course_code or "").strip()
        if not code and pc.course_id:
            try:
                code = pc.course.code
            except Exception:
                code = ""

        new_type = _coerce_course_type_name(pc.course_type_name, requirement_type=pc.requirement_type, course_code=code)
        new_level = _coerce_level_bucket(pc.level_bucket)

        changed = False
        if (pc.course_type_name or "").strip() != new_type:
            pc.course_type_name = new_type
            changed = True
        if (pc.level_bucket or "").strip() != new_level:
            pc.level_bucket = new_level
            changed = True

        # Keep transitional compatibility fields derived.
        pc.requirement_type = _derive_requirement_type(new_type, course_code=code)
        pc.course_type_category = _derive_course_type_category(new_type, course_code=code)

        if changed:
            pc.save(update_fields=["course_type_name", "level_bucket", "requirement_type", "course_type_category", "updated_at"])


def backwards(apps, schema_editor):
    # Non-destructive rollback: leave coerced values as-is.
    return


class Migration(migrations.Migration):
    dependencies = [
        ("advising", "0034_curriculum_plan_course_degree_audit_fields"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]

