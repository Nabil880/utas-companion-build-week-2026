"""
Import courses from legacy courses_egc.yaml into the Course table.
Uses defaults for missing fields so existing YAML (code, title, course_level, prerequisites) still works.
Run: python manage.py import_courses_from_yaml
"""
from pathlib import Path

from django.core.management.base import BaseCommand

try:
    import yaml
except ImportError:
    yaml = None

from apps.accounts.utas_branches import UtasBranch, branch_from_config_value
from apps.catalog.models import Course


# Defaults when YAML omits them (all current EGC courses)
DEFAULT_DEPARTMENT = "Engineering"
DEFAULT_UNIT = "Electrical, Electronics & Computer Engineering."
DEFAULT_SPECIALIZATION = "Computer Engineering"
DEFAULT_CREDIT_HOURS = 3
DEFAULT_HOURS_THEORY = 2
DEFAULT_HOURS_PRACTICAL = 2
DEFAULT_PASS_MARK = 67
DEFAULT_PASS_GRADE = "C"
DEFAULT_COURSE_TYPE = "Specialization Requirement"


def get_courses_yaml_path():
    from django.conf import settings
    path = Path(settings.BASE_DIR) / "legacy" / "streamlit" / "courses_egc.yaml"
    if path.exists():
        return path
    return Path(settings.BASE_DIR) / "courses_egc.yaml"


def normalize_prereqs(raw):
    if raw is None:
        return []
    if isinstance(raw, list):
        out = [str(p).strip() for p in raw if p and str(p).strip()]
        return [c for c in out if c.lower() not in ("none", "")]
    return []


def resolve_branch_for_course_yaml_entry(course_entry: dict) -> str | None:
    """
    Branch handling for YAML import.

    If the ``branch`` key is **absent**, return None so callers omit ``branch`` from
    ``update_or_create(..., defaults=...)`` — existing ``Course.branch`` is preserved on update;
    new courses get the model field default (Muscat).

    If ``branch`` is present (including null or empty string), normalize via
    ``branch_from_config_value``; invalid or blank values become ``UtasBranch.MUSCAT``.
    """
    if "branch" not in course_entry:
        return None
    raw = course_entry.get("branch")
    if raw is None:
        return UtasBranch.MUSCAT
    s = str(raw).strip()
    if not s:
        return UtasBranch.MUSCAT
    return branch_from_config_value(s) or UtasBranch.MUSCAT


class Command(BaseCommand):
    help = "Import courses from legacy/streamlit/courses_egc.yaml into the Course catalog (DB)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Only print what would be created/updated.",
        )

    def handle(self, *args, **options):
        if not yaml:
            self.stdout.write(self.style.ERROR("PyYAML is required. Install with: pip install pyyaml"))
            return
        path = get_courses_yaml_path()
        if not path.exists():
            self.stdout.write(self.style.ERROR(f"YAML not found: {path}"))
            return
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                cfg = yaml.safe_load(f) or {}
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Failed to load YAML: {e}"))
            return
        courses = cfg.get("courses") or []
        if not isinstance(courses, list):
            self.stdout.write(self.style.ERROR("YAML must contain a 'courses' list."))
            return

        dry_run = options["dry_run"]
        if dry_run:
            self.stdout.write("DRY RUN: no changes will be saved.")

        created = 0
        updated = 0
        # First pass: create/update each course (no prerequisites yet)
        for c in courses:
            if not isinstance(c, dict):
                continue
            code = (c.get("code") or "").strip()
            if not code:
                continue
            title = (c.get("title") or "").strip()
            course_level = (c.get("course_level") or "").strip()
            defaults = {
                "title": title or code,
                "course_level": course_level,
                "credit_hours": c.get("credit_hours", DEFAULT_CREDIT_HOURS),
                "hours_theory": c.get("hours_theory", DEFAULT_HOURS_THEORY),
                "hours_practical": c.get("hours_practical", DEFAULT_HOURS_PRACTICAL),
                "pass_mark": c.get("pass_mark", DEFAULT_PASS_MARK),
                "pass_grade": (c.get("pass_grade") or DEFAULT_PASS_GRADE).strip(),
                "course_type_text": (c.get("course_type") or DEFAULT_COURSE_TYPE).strip(),
                "department": (c.get("department") or DEFAULT_DEPARTMENT).strip(),
                "unit": (c.get("unit") or DEFAULT_UNIT).strip(),
                "specialization": (c.get("specialization") or DEFAULT_SPECIALIZATION).strip(),
                "active": c.get("active", True) if isinstance(c.get("active"), bool) else True,
            }
            br = resolve_branch_for_course_yaml_entry(c)
            if br is not None:
                defaults["branch"] = br
            if dry_run:
                self.stdout.write(f"Would upsert: {code} — {defaults['title']}")
                created += 1
                continue
            obj, was_created = Course.objects.update_or_create(code=code, defaults=defaults)
            if was_created:
                created += 1
            else:
                updated += 1

        # Second pass: set prerequisites (only if not dry_run)
        if not dry_run:
            for c in courses:
                if not isinstance(c, dict):
                    continue
                code = (c.get("code") or "").strip()
                if not code:
                    continue
                try:
                    course = Course.objects.get(code=code)
                except Course.DoesNotExist:
                    continue
                prereq_codes = normalize_prereqs(c.get("prerequisites"))
                prereqs = list(Course.objects.filter(code__in=prereq_codes))
                course.prerequisites.set(prereqs)

        self.stdout.write(
            self.style.SUCCESS(f"Done. Created: {created}, Updated: {updated}")
        )
