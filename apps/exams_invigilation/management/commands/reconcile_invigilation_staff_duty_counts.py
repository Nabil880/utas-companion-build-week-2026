from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.exams_invigilation.models import InvigilationCycle
from apps.exams_invigilation.services.staff_duty_reconciliation import (
    build_chart_calibration_preview,
    find_reconciliation_row_for_profile,
    format_chart_calibration_preview_table,
    format_staff_duty_reconciliation_table,
    run_staff_duty_reconciliation,
)

User = get_user_model()


class Command(BaseCommand):
    help = (
        "Reconcile staff-level chart duty counts against detailed schedule assignments. "
        "Dry-run by default; use --apply to quarantine fragments, backfill assignments, "
        "and resolve DemoGamma canonical profile."
    )

    def add_arguments(self, parser):
        parser.add_argument("cycle_id", type=int, help="Invigilation cycle primary key.")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Explicit dry-run (default when --apply is not passed).",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Apply fragment quarantine, assignment backfill, and DemoGamma resolution.",
        )
        parser.add_argument(
            "--skip-demo_gamma",
            action="store_true",
            help="Skip DemoGamma canonical email resolution.",
        )
        parser.add_argument(
            "--chart-calibration-preview",
            action="store_true",
            help="Show before/after chart duty count calibration preview (dry-run, no DB changes).",
        )
        parser.add_argument(
            "--actor-username",
            default="",
            help="Username for audit attribution (defaults to first active superuser).",
        )

    def handle(self, *args, **options):
        cycle_id = options["cycle_id"]
        apply = options["apply"]
        dry_run = not apply or options["dry_run"]

        try:
            cycle = InvigilationCycle.objects.get(pk=cycle_id)
        except InvigilationCycle.DoesNotExist as exc:
            raise CommandError(f"Invigilation cycle {cycle_id} was not found.") from exc

        if options["chart_calibration_preview"]:
            preview = build_chart_calibration_preview(cycle)
            self.stdout.write(format_chart_calibration_preview_table(preview))
            return

        actor = None
        if options["actor_username"]:
            actor = User.objects.filter(username=options["actor_username"], is_active=True).first()
            if not actor:
                raise CommandError(f"Active user {options['actor_username']!r} was not found.")
        elif apply:
            actor = User.objects.filter(is_superuser=True, is_active=True).order_by("pk").first()
            if not actor:
                raise CommandError("No active superuser available for audit attribution on --apply.")

        report = run_staff_duty_reconciliation(
            cycle=cycle,
            actor=actor,
            dry_run=dry_run,
            resolve_demo_gamma=not options["skip_demo_gamma"],
        )

        self.stdout.write(format_staff_duty_reconciliation_table(report))
        self.stdout.write("")
        self.stdout.write(f"Mode: {'DRY-RUN' if dry_run else 'APPLY'}")
        self.stdout.write(f"Fragments quarantined: {report.fragments_quarantined}")
        self.stdout.write(f"Assignments backfilled: {report.assignments_backfilled}")
        self.stdout.write(f"Chart cells relinked: {report.chart_cells_relinked}")
        if not options["skip_demo_gamma"]:
            self.stdout.write(
                f"DemoGamma resolved: {report.demo_gamma_resolved}"
                + (f" (profile {report.demo_gamma_profile_id})" if report.demo_gamma_profile_id else "")
            )

        demo_alpha = find_reconciliation_row_for_profile(report, raw_name_contains="demo_alpha")
        if demo_alpha:
            self.stdout.write("")
            self.stdout.write("DemoAlpha reconciliation:")
            self.stdout.write(f"  Chart codes: {', '.join(demo_alpha.chart_duty_codes)}")
            self.stdout.write(f"  Declared No of duties: {demo_alpha.duty_count_declared}")
            self.stdout.write(f"  Linked detailed: {demo_alpha.linked_detailed_count}")
            self.stdout.write(f"  Active assignments: {demo_alpha.active_assignment_count}")
            self.stdout.write(f"  My Duties visible (assignments only): {demo_alpha.my_duties_visible_count}")
            self.stdout.write(f"  Chart code count: {demo_alpha.chart_code_count}")
            self.stdout.write(f"  Status: {demo_alpha.mismatch_status}")
            if demo_alpha.missing_detailed_links:
                self.stdout.write(f"  Missing detailed links: {', '.join(demo_alpha.missing_detailed_links)}")

        mismatch_rows = [row for row in report.rows if row.mismatch_status != "OK"]
        if mismatch_rows:
            self.stdout.write("")
            self.stdout.write(f"Mismatches ({len(mismatch_rows)}):")
            for row in mismatch_rows:
                self.stdout.write(
                    f"  - {row.chart_staff_name_raw}: {row.mismatch_status}"
                    + (f" (missing: {', '.join(row.missing_detailed_links)})" if row.missing_detailed_links else "")
                )
