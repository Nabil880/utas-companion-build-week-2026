from django.core.management.base import BaseCommand, CommandError

from apps.accounts.utas_branches import UtasBranch, branch_from_config_value
from apps.ejada.services.roster_readiness_services import (
    build_roster_readiness_report,
    export_roster_readiness_csv,
    format_roster_readiness_report,
    resolve_ejada_cycle,
)


class Command(BaseCommand):
    help = (
        "Report Ejada staff roster readiness for a branch/unit before issuing objectives. "
        "Optional cycle filters plan issuance columns."
    )

    def add_arguments(self, parser):
        parser.add_argument("--branch", required=True, help="UTAS branch, e.g. Muscat.")
        parser.add_argument(
            "--unit",
            required=True,
            help='Unit name, e.g. "Electrical, Electronics & Computer Engineering".',
        )
        parser.add_argument("--cycle-id", type=int, default=None, help="Ejada cycle primary key.")
        parser.add_argument("--academic-year", default="", help="Academic year with --semester.")
        parser.add_argument("--semester", default="", help="Semester label with --academic-year.")
        parser.add_argument(
            "--output",
            default="",
            help="CSV export path (default: tmp/ejada_roster_readiness.csv).",
        )
        parser.add_argument("--no-export", action="store_true", help="Skip CSV export.")

    def handle(self, *args, **options):
        branch = branch_from_config_value(options["branch"])
        if not branch:
            raise CommandError(f"Unrecognized branch: {options['branch']!r}")

        unit = (options["unit"] or "").strip()
        if not unit:
            raise CommandError("--unit is required.")

        cycle = resolve_ejada_cycle(
            branch=branch,
            unit=unit,
            cycle_id=options["cycle_id"],
            academic_year=options["academic_year"],
            semester=options["semester"],
        )
        if options["cycle_id"] and not cycle:
            raise CommandError(f"Ejada cycle not found: id={options['cycle_id']}")
        if (options["academic_year"] or options["semester"]) and not cycle:
            raise CommandError(
                "Ejada cycle not found for branch/unit/academic-year/semester combination."
            )

        report = build_roster_readiness_report(branch=branch, unit=unit, cycle=cycle)
        self.stdout.write(format_roster_readiness_report(report))

        if not options["no_export"]:
            from pathlib import Path

            from django.conf import settings

            output = options["output"]
            if output:
                path = Path(output)
                if not path.is_absolute():
                    path = Path(settings.BASE_DIR) / path
            else:
                path = None
            written = export_roster_readiness_csv(report, path)
            self.stdout.write("")
            self.stdout.write(self.style.SUCCESS(f"CSV export: {written}"))

        summary = report.summary
        self.stdout.write("")
        self.stdout.write(
            f"Ready summary: eligible={summary.eligible_profiles}, blockers={summary.blocker_profiles}, "
            f"warnings={summary.warning_profiles}, already issued={summary.already_issued}, "
            f"missing plans={summary.missing_plans}, unresolved templates={summary.unresolved_templates}"
        )
