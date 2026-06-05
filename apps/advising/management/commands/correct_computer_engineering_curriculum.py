"""
Re-apply the canonical Computer Engineering curriculum table (corrected workbook).

  python manage.py correct_computer_engineering_curriculum
  python manage.py correct_computer_engineering_curriculum --all-plans
  python manage.py correct_computer_engineering_curriculum --curriculum-version 2026
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.advising.computer_engineering_canonical_apply import apply_computer_engineering_canonical_patch


class Command(BaseCommand):
    help = "Hard-align Computer Engineering curriculum plan rows to the canonical workbook mapping."

    def add_arguments(self, parser):
        parser.add_argument(
            "--all-plans",
            action="store_true",
            help="Include inactive Computer Engineering plans (default: active plans only).",
        )
        parser.add_argument(
            "--curriculum-version",
            default="",
            dest="curriculum_version",
            help="If set, only plans with this curriculum_version are updated.",
        )

    def handle(self, *args, **options):
        active_only = not options["all_plans"]
        cv = (options.get("curriculum_version") or "").strip() or None
        stats = apply_computer_engineering_canonical_patch(active_only=active_only, curriculum_version=cv)
        self.stdout.write(self.style.SUCCESS(str(stats)))
