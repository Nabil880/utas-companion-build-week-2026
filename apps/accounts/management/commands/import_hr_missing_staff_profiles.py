from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.hr_missing_staff_import import (
    default_import_csv_path,
    export_import_report_csv,
    format_import_report,
    run_hr_missing_staff_import,
)
from apps.accounts.hr_roster import get_hr_roster_path, parse_hr_roster_workbook
from apps.accounts.hr_roster_reconciliation import (
    build_hr_reconciliation_report,
    format_hr_reconciliation_report,
)


class Command(BaseCommand):
    help = (
        "Import missing Engineering staff from HR reconciliation CSV (hr_missing_in_db.csv). "
        "Dry-run by default; pass --apply to create User + StaffProfile records."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--csv",
            dest="csv_path",
            default="",
            help="Path to hr_missing_in_db.csv (default: tmp/hr_missing_in_db.csv).",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Create User + StaffProfile records (default is dry-run only).",
        )
        parser.add_argument(
            "--export-report",
            dest="export_report",
            default="",
            help="Optional path for row-level import report CSV (default: tmp/hr_missing_import_report.csv on apply).",
        )

    def handle(self, *args, **options):
        csv_path = default_import_csv_path(options["csv_path"] or None)
        if not csv_path.exists():
            raise CommandError(
                f"Import CSV not found: {csv_path}. "
                "Run report_hr_roster_reconciliation first or pass --csv."
            )

        apply = bool(options["apply"])
        if apply:
            self.stdout.write(self.style.WARNING("Applying HR missing staff import (creating records)."))
        else:
            self.stdout.write("Dry-run only — no database changes. Pass --apply to create records.")

        try:
            report = run_hr_missing_staff_import(csv_path=csv_path, apply=apply)
        except (FileNotFoundError, ValueError) as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(format_import_report(report))

        export_path = options["export_report"]
        if export_path:
            report_csv = Path(export_path)
            if not report_csv.is_absolute():
                from django.conf import settings

                report_csv = Path(settings.BASE_DIR) / report_csv
        elif apply:
            from django.conf import settings

            report_csv = Path(settings.BASE_DIR) / "tmp" / "hr_missing_import_report.csv"
        else:
            report_csv = None

        if report_csv is not None:
            written = export_import_report_csv(report, report_csv)
            self.stdout.write("")
            self.stdout.write(self.style.SUCCESS(f"Import report CSV: {written}"))

        summary = report.summary
        self.stdout.write("")
        self.stdout.write(
            f"Summary: read={summary.rows_read}, unique={summary.unique_emails}, "
            f"created={summary.created}, already_exists={summary.already_exists}, "
            f"duplicates_skipped={summary.duplicate_rows_skipped}, "
            f"name_review={summary.needs_review_name_match}, "
            f"invalid={summary.invalid_email}, scope_error={summary.scope_error}, failed={summary.failed}"
        )

        if apply:
            roster_path = get_hr_roster_path()
            if roster_path.exists():
                self.stdout.write("")
                self.stdout.write(self.style.SUCCESS("Post-import HR reconciliation:"))
                parse_result = parse_hr_roster_workbook(roster_path)
                hr_report = build_hr_reconciliation_report(parse_result)
                self.stdout.write(format_hr_reconciliation_report(hr_report))
                hr_summary = hr_report.summary
                self.stdout.write("")
                self.stdout.write(
                    f"Updated HR missing in DB={hr_summary.hr_missing_in_db} "
                    f"(matched={hr_summary.matched_in_db})"
                )
            else:
                self.stdout.write(
                    self.style.WARNING(
                        f"HR roster not found at {roster_path}; skipped post-import reconciliation."
                    )
                )
