"""
Link curriculum plan rows to real catalog Course records by creating minimal stub
courses when needed.

Phase 1 data foundation command: curriculum plans may contain "plan-only" rows
(planned_course_code/title) when the institutional catalog is missing shared /
external courses. Deterministic projections require catalog.Course rows.

Core logic lives in ``apps.advising.curriculum_catalog_link``.

Usage:
  python manage.py link_curriculum_plan_courses_to_catalog --dry-run
  python manage.py link_curriculum_plan_courses_to_catalog --specialization "Computer Engineering"
  python manage.py link_curriculum_plan_courses_to_catalog --plan-version 2026
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.advising.curriculum_catalog_link import materialize_stub_plan_course_rows
from apps.advising.models import CurriculumPlanCourse


class Command(BaseCommand):
    help = "Create/link stub catalog courses for plan-only CurriculumPlanCourse rows."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Print actions without writing.")
        parser.add_argument(
            "--specialization",
            default="",
            help="If set, only process plans for this specialization string.",
        )
        parser.add_argument(
            "--plan-version",
            default="",
            help="If set, only process plans for this curriculum_version string.",
        )
        parser.add_argument(
            "--workbook",
            default="",
            help='Optional path to EECE workbook (.xlsx). If provided (or found at BASE_DIR/"course details - EECEU.xlsx"), stub course fields are filled from it when possible.',
        )

    def handle(self, *args, **options):
        dry_run = bool(options["dry_run"])
        specialization = (options.get("specialization") or "").strip()
        version = (options.get("plan_version") or "").strip()
        workbook_arg = (options.get("workbook") or "").strip()

        qs = CurriculumPlanCourse.objects.select_related("plan").filter(course__isnull=True).exclude(planned_course_code="")
        if specialization:
            qs = qs.filter(plan__specialization=specialization)
        if version:
            qs = qs.filter(plan__curriculum_version=version)

        rows = list(qs.order_by("plan__specialization", "plan__curriculum_version", "display_order", "id"))
        if not rows:
            self.stdout.write(self.style.SUCCESS("No plan-only curriculum rows found. Nothing to link."))
            return

        self.stdout.write(self.style.NOTICE(f"Plan-only curriculum rows found: {len(rows)}"))
        if dry_run:
            self.stdout.write(self.style.WARNING("DRY RUN: no changes will be saved."))

        wb_path = None
        if workbook_arg:
            wb_path = Path(workbook_arg)
        elif (Path(settings.BASE_DIR) / "course details - EECEU.xlsx").is_file():
            wb_path = Path(settings.BASE_DIR) / "course details - EECEU.xlsx"

        stats = materialize_stub_plan_course_rows(qs, dry_run=dry_run, workbook_path=str(wb_path) if wb_path else None)
        if dry_run:
            for pc in rows:
                code = (pc.planned_course_code or "").strip().upper().replace(" ", "")
                if code:
                    self.stdout.write(f"Would link: {pc.plan.specialization} {pc.plan.curriculum_version} · {code}")

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS(f"Stub courses created (or would create in dry-run): {stats['courses_created']}"))
        self.stdout.write(self.style.SUCCESS(f"Curriculum rows linked: {stats['linked']}"))
        if stats.get("workbook_enriched"):
            self.stdout.write(self.style.NOTICE(f"Workbook matches used (best-effort): {stats['workbook_enriched']}"))
        if stats.get("skipped_missing_code"):
            self.stdout.write(self.style.WARNING(f"Skipped rows with empty planned_course_code: {stats['skipped_missing_code']}"))
