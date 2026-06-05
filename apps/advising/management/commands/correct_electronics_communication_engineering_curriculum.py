"""
Re-apply the canonical Electronics and Communication Engineering curriculum table.

  python manage.py correct_electronics_communication_engineering_curriculum
  python manage.py correct_electronics_communication_engineering_curriculum --all-plans
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.advising.electronics_communication_engineering_canonical_apply import (
    apply_electronics_communication_engineering_canonical_patch,
)


class Command(BaseCommand):
    help = "Hard-align Electronics and Communication Engineering curriculum plans to the canonical workbook mapping."

    def add_arguments(self, parser):
        parser.add_argument(
            "--all-plans",
            action="store_true",
            help="Include inactive plans (default: active plans only).",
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
        stats = apply_electronics_communication_engineering_canonical_patch(active_only=active_only, curriculum_version=cv)
        self.stdout.write(self.style.SUCCESS(str(stats)))
