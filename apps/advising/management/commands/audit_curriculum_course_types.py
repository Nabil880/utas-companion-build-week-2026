"""
Audit and repair CurriculumPlanCourse.course_type_name for active 2026 engineering plans.

Official values come from Python canonical tables (``data/*_canonical.py``), not heuristics.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.advising.curriculum_course_type_integrity import (
    TARGET_2026_SPECIALIZATIONS,
    audit_curriculum_plan,
    repair_curriculum_plan_course_types_from_canonical,
)
from apps.advising.models import CurriculumPlan


class Command(BaseCommand):
    help = "Report invalid course_type_name values; optional --fix from canonical Python tables."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--fix",
            action="store_true",
            help="Update course_type_name (and derived fields) from canonical row tables.",
        )
        parser.add_argument(
            "--specialization",
            default="",
            help="Limit to one specialization (e.g. 'Computer Engineering'). Default: all target 2026 plans.",
        )
        parser.add_argument(
            "--all-active-plans",
            action="store_true",
            help="Same as default scope: all three active 2026 EECE canonical plans.",
        )

    def handle(self, *args, **options):
        fix = options["fix"]
        spec_filter = (options.get("specialization") or "").strip()

        specs: list[str]
        if spec_filter:
            specs = [spec_filter]
        else:
            specs = sorted(TARGET_2026_SPECIALIZATIONS)

        for spec in specs:
            plan = (
                CurriculumPlan.objects.filter(specialization=spec, curriculum_version="2026", active=True)
                .order_by("-updated_at")
                .first()
            )
            if not plan:
                self.stdout.write(self.style.WARNING(f"No active 2026 curriculum plan for specialization={spec!r}"))
                continue

            report = audit_curriculum_plan(plan)
            self.stdout.write(
                f"[{spec}] plan_id={report.plan_id} version={report.curriculum_version} "
                f"distinct_types={len(report.distinct_course_type_names)}"
            )
            self.stdout.write(f"  distinct course_type_name: {report.distinct_course_type_names}")
            self.stdout.write(f"  invalid row count: {len(report.invalid_rows)}")
            for row in report.invalid_rows[:50]:
                self.stdout.write(
                    f"    pk={row.get('pk')} code={row.get('code')} issue={row.get('issue')} stored={row.get('stored')!r}"
                )
            if len(report.invalid_rows) > 50:
                self.stdout.write(f"    ... ({len(report.invalid_rows) - 50} more)")
            if report.unresolved_codes:
                self.stdout.write(
                    self.style.WARNING(f"  codes in DB with no canonical definition ({len(report.unresolved_codes)}): {report.unresolved_codes[:30]}")
                )
                if len(report.unresolved_codes) > 30:
                    self.stdout.write("    ...")

            if fix:
                result = repair_curriculum_plan_course_types_from_canonical(plan, dry_run=False)
                self.stdout.write(self.style.SUCCESS(f"  repaired rows updated: {result.updated}"))
                report2 = audit_curriculum_plan(plan)
                self.stdout.write(f"  after fix — invalid row count: {len(report2.invalid_rows)}")
                if report2.unresolved_codes:
                    self.stdout.write(
                        self.style.WARNING(f"  unresolved (no canonical row) codes remain: {report2.unresolved_codes}")
                    )
