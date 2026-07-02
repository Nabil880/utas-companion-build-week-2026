from django.core.management.base import BaseCommand, CommandError

from apps.exams_invigilation.models import InvigilationCycle
from apps.exams_invigilation.teams_verified_reconciliation import (
    default_approved_path,
    default_mapping_path,
    format_teams_verified_dry_run_table,
    load_approved_raw_names,
    run_teams_verified_reconciliation,
)


class Command(BaseCommand):
    help = (
        "Reconcile Head-approved Teams-verified extracted names to StaffProfile records "
        "and apply invigilation cycle staff matches. Dry-run by default."
    )

    def add_arguments(self, parser):
        parser.add_argument("cycle_id", type=int, help="Invigilation cycle primary key.")
        parser.add_argument(
            "input_file",
            nargs="?",
            default="",
            help="Teams-verified mapping file (default: invigilation_teams_verified_mapping_cycle_<id>.txt).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Explicit dry-run (default when --apply is not passed).",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Apply approved LINK_EXISTING_PROFILE and CREATE rows only.",
        )
        parser.add_argument(
            "--approved-raw-names",
            default="",
            help="Path to approved raw extracted names manifest (required for --apply).",
        )

    def handle(self, *args, **options):
        cycle_id = options["cycle_id"]
        try:
            cycle = InvigilationCycle.objects.get(pk=cycle_id)
        except InvigilationCycle.DoesNotExist as exc:
            raise CommandError(f"Invigilation cycle {cycle_id} was not found.") from exc

        input_path = default_mapping_path(options["input_file"] or None)
        if not input_path.exists():
            default_name = f"invigilation_teams_verified_mapping_cycle_{cycle_id}.txt"
            alt = default_mapping_path(default_name)
            if alt.exists():
                input_path = alt
            else:
                raise CommandError(f"Input file not found: {input_path}")

        approved_raw_names = None
        if options["approved_raw_names"]:
            approved_path = default_approved_path(options["approved_raw_names"])
            if not approved_path.exists():
                raise CommandError(f"Approved raw-names file not found: {approved_path}")
            approved_raw_names = load_approved_raw_names(approved_path)
            if not approved_raw_names:
                raise CommandError(f"Approved raw-names file is empty: {approved_path}")

        apply = bool(options["apply"])
        if apply and approved_raw_names is None:
            raise CommandError("Apply requires --approved-raw-names with an explicit approval manifest.")

        if apply:
            self.stdout.write(
                self.style.WARNING(
                    f"Applying Teams-verified reconciliation for cycle {cycle_id} from {input_path.name} "
                    f"({len(approved_raw_names or [])} approved raw names)."
                )
            )
        else:
            self.stdout.write("Dry-run only — no database changes. Pass --apply after Head review.")

        report = run_teams_verified_reconciliation(
            cycle=cycle,
            input_path=input_path,
            apply=apply,
            approved_raw_names=approved_raw_names,
        )
        self.stdout.write(format_teams_verified_dry_run_table(report))

        if apply:
            self.stdout.write("")
            self.stdout.write(
                f"Applied: approved={report.approved_apply_count}, linked={report.applied_linked}, "
                f"created={report.applied_created}, aliases_created={report.aliases_created}, "
                f"aliases_updated={report.aliases_updated}, assignments={report.assignments_updated}, "
                f"chart_rows={report.chart_rows_updated}, skipped={report.skipped_apply_count}"
            )
