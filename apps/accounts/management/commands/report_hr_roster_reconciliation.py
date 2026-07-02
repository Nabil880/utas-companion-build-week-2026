from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.hr_roster import get_hr_roster_path, parse_hr_roster_workbook
from apps.accounts.hr_roster_reconciliation import (
    build_hr_reconciliation_report,
    export_hr_reconciliation_csvs,
    format_hr_reconciliation_report,
)


class Command(BaseCommand):
    help = (
        "Dry-run reconciliation of the Engineering HR roster against StaffProfile/User records. "
        "Exports CSV intake files; does not mutate the database."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--roster",
            dest="roster",
            default="",
            help="Path to HR roster spreadsheet (defaults to repo-root UPDATED Engineering roster file).",
        )
        parser.add_argument(
            "--output-dir",
            dest="output_dir",
            default="",
            help="Directory for CSV exports (default: tmp/ under project root).",
        )

    def handle(self, *args, **options):
        roster_path = get_hr_roster_path(options["roster"] or None)
        if not roster_path.exists():
            raise CommandError(
                f"HR roster file not found: {roster_path}. "
                "Place the Engineering staff directory spreadsheet at repo root or pass --roster."
            )

        try:
            parse_result = parse_hr_roster_workbook(roster_path)
        except Exception as exc:
            raise CommandError(str(exc)) from exc

        report = build_hr_reconciliation_report(parse_result)
        output_dir = Path(options["output_dir"]) if options["output_dir"] else None
        paths = export_hr_reconciliation_csvs(report, parse_result, export_dir=output_dir)

        self.stdout.write(format_hr_reconciliation_report(report))
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("CSV exports written:"))
        for key, path in paths.items():
            self.stdout.write(f"- {key}: {path}")
        summary = report.summary
        self.stdout.write("")
        self.stdout.write(
            f"HR roster rows read: {summary.hr_rows_read}; "
            f"matched in DB: {summary.matched_in_db}; "
            f"HR missing in DB: {summary.hr_missing_in_db}; "
            f"DB missing in HR: {summary.db_missing_in_hr}"
        )
        self.stdout.write(
            "Fill email/designation/office in intake CSVs before any future import. "
            "Do not edit source names unless correcting an intentional typo."
        )
