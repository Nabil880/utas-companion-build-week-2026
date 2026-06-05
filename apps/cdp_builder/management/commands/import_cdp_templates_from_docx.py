from __future__ import annotations

from pathlib import Path
import re

from django.core.management.base import BaseCommand
from django.conf import settings

from apps.catalog.models import Course
from apps.cdp_builder.extract_cdp_from_docx import extract_cdp_from_docx
from apps.cdp_builder.extract_cdp_from_pdf import extract_cdp_from_pdf
from apps.cdp_builder.models import CDPTemplate


DEFAULT_DIR = "media/cdp_templates_bulk"


def _normalize_course_code(raw: str) -> str:
    """
    Normalise any raw course code-like text to a canonical code:
    - Uppercase
    - Remove spaces in patterns like 'EGEL 3220' -> 'EGEL3220'
    - Prefer codes starting with 'EG' (EGCO, EGEL, EGEC, EGEE, EGCP, etc.)
    - Fallback: any token that looks like [A-Z]{3,5}\\d{3,5}
    """
    if not raw:
        return ""
    s = str(raw).upper().strip()
    # Collapse internal whitespace so 'EGEL 3220' becomes 'EGEL3220'.
    # Also remove underscores, since filenames often have patterns like '..._EGCO4120_...'.
    s_no_space = re.sub(r"[\s_]+", "", s)
    # First, prefer EG*-style codes (EGCO, EGEL, EGEC, EGEE, EGCP, etc.) so we don't
    # accidentally grab the preceding 'A' in patterns like 'AEGCO4120'.
    m = re.search(r"EG[A-Z]{1,3}\d{3,5}", s_no_space)
    if m:
        return m.group(0)
    # Next, generic course-code-like pattern.
    m2 = re.search(r"[A-Z]{3,5}\d{3,5}", s_no_space)
    if m2:
        return m2.group(0)
    # As a final fallback, try on the original string (in case spacing helps).
    m3 = re.search(r"[A-Z]{3,5}\d{3,5}", s)
    return m3.group(0) if m3 else ""


def _guess_course_code_from_filename(filename: str) -> str:
    """
    Best-effort: find something like EGCO3120 in the filename.
    """
    return _normalize_course_code(filename)


def _abs_path(p: str) -> Path:
    path = Path(p)
    if path.is_absolute():
        return path
    return Path(settings.BASE_DIR) / path


class Command(BaseCommand):
    help = "Bulk import CDP templates from .docx files into CDPTemplate (one per course code)."

    def add_arguments(self, parser):
        parser.add_argument(
            "path",
            nargs="?",
            default=None,
            help=f"Directory containing .docx files (default: {DEFAULT_DIR}).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Parse and report what would be imported, but do not write to DB.",
        )
        parser.add_argument(
            "--inactive",
            action="store_true",
            help="Create/update templates as inactive (active=False).",
        )

    def handle(self, *args, **options):
        path_arg = options.get("path") or DEFAULT_DIR
        dry_run = bool(options.get("dry_run"))
        make_inactive = bool(options.get("inactive"))

        folder = _abs_path(path_arg)
        if not folder.exists() or not folder.is_dir():
            self.stdout.write(self.style.ERROR(f"Folder not found: {folder}"))
            return

        # Support both .docx and .pdf templates; PDFs are parsed using a
        # best-effort text extractor (see extract_cdp_from_pdf).
        files = sorted(list(folder.glob("*.docx")) + list(folder.glob("*.pdf")))
        if not files:
            self.stdout.write(self.style.WARNING(f"No .docx files found in: {folder}"))
            return

        created = updated = skipped = errors = 0

        def _safe_int(val, default: int) -> int:
            try:
                return int(str(val).strip())
            except Exception:
                return default

        for fp in files:
            try:
                b = fp.read_bytes()
            except Exception as e:
                errors += 1
                self.stdout.write(self.style.ERROR(f"[read-failed] {fp.name}: {e}"))
                continue

            # Extract template data from the document body (prefer over filename).
            try:
                suffix = fp.suffix.lower()
                if suffix == ".docx":
                    extracted_code, extracted_title, data = extract_cdp_from_docx(b)
                elif suffix == ".pdf":
                    extracted_code, extracted_title, data = extract_cdp_from_pdf(b)
                else:  # pragma: no cover - defensive; glob already filters
                    skipped += 1
                    self.stdout.write(self.style.WARNING(f"[skip] {fp.name}: unsupported extension {suffix}"))
                    continue
            except Exception as e:
                errors += 1
                self.stdout.write(self.style.ERROR(f"[extract-failed] {fp.name}: {e}"))
                continue

            # Normalise course code from extracted document text; only fall back to filename if needed.
            code = _normalize_course_code(extracted_code) or _guess_course_code_from_filename(fp.name)
            if not code:
                skipped += 1
                self.stdout.write(self.style.WARNING(f"[skip] {fp.name}: could not determine course code"))
                continue

            # Either find existing Course or create a new one using extracted data.
            title = (extracted_title or "").strip()
            course = Course.objects.filter(code=code).first()
            if not course:
                credit_hours = _safe_int((data or {}).get("credit_hours") or 3, 3)
                hours_theory = _safe_int((data or {}).get("contact_hours_theory") or 2, 2)
                hours_practical = _safe_int((data or {}).get("contact_hours_practical") or 2, 2)
                course_level = (data or {}).get("course_level") or ""
                pass_grade = (data or {}).get("passing_grade") or ""
                course_type_list = (data or {}).get("course_type") or []
                if isinstance(course_type_list, list) and course_type_list:
                    course_type = str(course_type_list[0])
                else:
                    course_type = str(course_type_list or "")
                specialization = ""
                if code.startswith("EGCO"):
                    specialization = "Computer Engineering"

                course = Course.objects.create(
                    code=code,
                    title=title or f"Course {code}",
                    credit_hours=credit_hours,
                    hours_theory=hours_theory,
                    hours_practical=hours_practical,
                    course_level=course_level,
                    pass_mark=67,
                    pass_grade=str(pass_grade),
                    course_type_text=course_type,
                    department="Engineering",
                    unit="",
                    specialization=specialization,
                    active=True,
                )
                self.stdout.write(self.style.SUCCESS(f"[created-course] {code}: {fp.name}"))
            else:
                if not title:
                    title = course.title

            if dry_run:
                self.stdout.write(f"[dry-run] {code}: {title} <- {fp.name}")
                continue

            obj, was_created = CDPTemplate.objects.update_or_create(
                course=course,
                defaults={
                    "title": title,
                    "data": data or {},
                    "source": "DOCX",
                    "active": not make_inactive,
                },
            )
            if was_created:
                created += 1
                self.stdout.write(self.style.SUCCESS(f"[created] {code}: {fp.name}"))
            else:
                updated += 1
                self.stdout.write(self.style.SUCCESS(f"[updated] {code}: {fp.name}"))

        summary = f"Done. created={created} updated={updated} skipped={skipped} errors={errors}"
        self.stdout.write(self.style.SUCCESS(summary) if errors == 0 else self.style.WARNING(summary))

