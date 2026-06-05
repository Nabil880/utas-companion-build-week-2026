"""
Set Course.prerequisites from EECE workbook columns (prerequisite + co-requisite).

For each course code that appears in the workbook and exists in catalog_course,
replaces M2M prerequisites with codes parsed from the workbook (only links to
courses that exist in the DB). NONE / empty => clear prerequisites.

  python manage.py sync_eece_prerequisites_from_workbook
  python manage.py sync_eece_prerequisites_from_workbook --dry-run
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.catalog.management.db_connection import check_database_connection
from apps.catalog.eece_workbook import default_workbook_path, load_workbook_courses, parse_prerequisite_codes
from apps.catalog.models import Course

try:
    import openpyxl
except ImportError:
    openpyxl = None


class Command(BaseCommand):
    help = "Sync catalog Course.prerequisites from EECE Excel workbook (prereq + co-req columns)."

    def add_arguments(self, parser):
        parser.add_argument(
            "workbook",
            nargs="?",
            default=None,
            help='Path to .xlsx (default: BASE_DIR / "course details - EECEU.xlsx")',
        )
        parser.add_argument(
            "--unit",
            default="",
            help="If set, only update courses whose unit contains this substring (case-insensitive).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print actions without writing to the database.",
        )

    def handle(self, *args, **options):
        if openpyxl is None:
            self.stderr.write(self.style.ERROR("Install openpyxl: pip install openpyxl"))
            return
        if not check_database_connection(self):
            return

        base = Path(settings.BASE_DIR)
        raw_path = options["workbook"]
        path = Path(raw_path) if raw_path else default_workbook_path(base)
        if not path.is_file():
            self.stderr.write(self.style.ERROR(f"Workbook not found: {path}"))
            return

        code_to_info, _ = load_workbook_courses(path)
        unit_filter = (options.get("unit") or "").strip()
        qs = Course.objects.all()
        if unit_filter:
            qs = qs.filter(unit__icontains=unit_filter)
        db_codes = set(qs.values_list("code", flat=True))
        code_to_pk = dict(qs.values_list("code", "pk"))

        dry_run = options["dry_run"]
        updated = 0
        skipped_not_in_db = 0
        missing_prereq_targets: list[tuple[str, str]] = []

        self.stdout.write(self.style.NOTICE(f"Workbook: {path}"))
        if unit_filter:
            self.stdout.write(f"Catalog scope: unit contains {unit_filter!r} ({len(db_codes)} courses)")
        wb_codes = set(code_to_info)
        self.stdout.write(
            f"Workbook rows: {len(code_to_info)} | In catalog scope: {len(wb_codes & db_codes)}"
        )
        self.stdout.write("")

        def run_updates():
            nonlocal updated, skipped_not_in_db
            for code, info in sorted(code_to_info.items(), key=lambda x: x[0]):
                if code not in db_codes:
                    skipped_not_in_db += 1
                    continue
                wanted_codes = parse_prerequisite_codes(info.prereq_code, info.coreq_code)
                prereq_pks: list[int] = []
                for pc in wanted_codes:
                    if pc == code:
                        continue
                    if pc not in code_to_pk:
                        missing_prereq_targets.append((code, pc))
                        continue
                    prereq_pks.append(code_to_pk[pc])
                course = Course.objects.get(pk=code_to_pk[code])
                if dry_run:
                    linked = [c for c in wanted_codes if c != code and c in code_to_pk]
                    self.stdout.write(f"  {code}: prerequisites -> {linked}")
                else:
                    course.prerequisites.set(prereq_pks)
                updated += 1

        if dry_run:
            run_updates()
        else:
            with transaction.atomic():
                run_updates()

        self.stdout.write("")
        if dry_run:
            self.stdout.write(self.style.WARNING("Dry run — no database changes."))
        else:
            self.stdout.write(self.style.SUCCESS(f"Updated prerequisites for {updated} courses."))
        if skipped_not_in_db:
            self.stdout.write(f"Workbook codes not in catalog scope: {skipped_not_in_db}")
        if missing_prereq_targets:
            self.stdout.write(self.style.WARNING("Prerequisite codes not in catalog (skipped as links):"))
            for course_code, prereq_code in sorted(set(missing_prereq_targets))[:200]:
                self.stdout.write(f"  {course_code} -> {prereq_code}")
            if len(set(missing_prereq_targets)) > 200:
                self.stdout.write("  ...")
