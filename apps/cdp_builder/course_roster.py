"""
Load course roster for CDP: prefer database (Course model), fallback to courses_egc.yaml.
"""
from pathlib import Path

from django.conf import settings

try:
    import yaml
except ImportError:
    yaml = None


def get_courses_yaml_path():
    path = Path(settings.BASE_DIR) / "legacy" / "streamlit" / "courses_egc.yaml"
    if path.exists():
        return path
    return Path(settings.BASE_DIR) / "courses_egc.yaml"


def _course_to_dict(course):
    """Turn a Course instance into the dict shape expected by CDP forms and autofill."""
    from apps.catalog.course_practical_lab import course_has_practical_lab_component

    lab_flag = course_has_practical_lab_component(course)
    return {
        "code": course.code,
        "title": course.title,
        "course_level": course.course_level or "",
        "prerequisites": [p.code for p in course.prerequisites.all()],
        "credit_hours": course.credit_hours,
        "hours_theory": course.hours_theory,
        "hours_practical": course.hours_practical,
        "pass_mark": course.pass_mark,
        "pass_grade": course.pass_grade or "",
        "course_type": getattr(course, "course_type_text", "") or "",
        "course_type_no": getattr(course, "course_type", None),
        "has_practical_lab": True if lab_flag is None else lab_flag,
        "department": course.department or "",
        "unit": course.unit or "",
        "specialization": course.specialization or "",
    }


def load_courses():
    """
    Return list of dicts: code, title, course_level, prerequisites, plus full course-detail keys.
    Prefer active courses from the database (Course model); fallback to YAML if no courses in DB.
    """
    try:
        from apps.catalog.models import Course

        if Course.objects.filter(active=True).exists():
            return [
                _course_to_dict(c)
                for c in Course.objects.filter(active=True).prefetch_related("prerequisites")
            ]
    except Exception:
        pass

    if not yaml:
        return []
    path = get_courses_yaml_path()
    if not path.exists():
        return []
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            cfg = yaml.safe_load(f) or {}
    except Exception:
        return []
    courses = cfg.get("courses") or []
    if not isinstance(courses, list):
        return []
    out = []
    for c in courses:
        if not isinstance(c, dict):
            continue
        prereqs = c.get("prerequisites")
        if isinstance(prereqs, list):
            prereqs = [str(p).strip() for p in prereqs if p and str(p).strip().lower() not in ("none", "")]
        else:
            prereqs = []
        out.append({
            "code": (c.get("code") or "").strip(),
            "title": (c.get("title") or "").strip(),
            "course_level": (c.get("course_level") or "").strip(),
            "prerequisites": prereqs,
            "credit_hours": c.get("credit_hours", 3),
            "hours_theory": c.get("hours_theory", 2),
            "hours_practical": c.get("hours_practical", 2),
            "pass_mark": c.get("pass_mark", 67),
            "pass_grade": (c.get("pass_grade") or "").strip(),
            "course_type": (c.get("course_type") or "").strip(),
            "course_type_no": c.get("course_type_no"),
            "has_practical_lab": c.get("has_practical_lab", True),
            "department": (c.get("department") or "").strip(),
            "unit": (c.get("unit") or "").strip(),
            "specialization": (c.get("specialization") or "").strip(),
        })
    return [x for x in out if x.get("code")]


# Dropdown options for CDP form (match spec)
COURSE_LEVEL_CHOICES = [
    ("Diploma FY", "Diploma FY"),
    ("Diploma SY", "Diploma SY"),
    ("Advanced Diploma", "Advanced Diploma"),
    ("Bachelor", "Bachelor"),
    ("Masters", "Masters"),
]

SEMESTER_TERM_CHOICES = [
    ("Fall", "Fall"),
    ("Spring", "Spring"),
    ("Summer", "Summer"),
]

COURSE_TYPE_OPTIONS = [
    "University Requirement",
    "College Requirement",
    "University Elective",
    "Specialization Requirement",
    "Department Requirement",
    "Specialization Elective",
    "Department Elective",
]
