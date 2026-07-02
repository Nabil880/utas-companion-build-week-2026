from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.hr_identity_resolution import (
    default_resolution_csv_path,
    format_resolution_report,
    run_identity_resolutions,
)
from apps.accounts.hr_roster import get_hr_roster_path, parse_hr_roster_workbook
from apps.accounts.hr_roster_reconciliation import (
    build_hr_reconciliation_report,
    format_hr_reconciliation_report,
)


class Command(BaseCommand):
    help = (
        "Apply reviewed HR identity resolutions (accepted email variants and separate profiles). "
        "Dry-run by default; pass --apply to mutate the database."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--csv",
            dest="csv_path",
            default="",
            help="Path to hr_identity_resolution_review.csv (default: apps/accounts/data/...).",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Apply resolutions (default is dry-run only).",
        )

    def handle(self, *args, **options):
        csv_path = default_resolution_csv_path(options["csv_path"] or None)
        if not csv_path.exists():
            raise CommandError(
                f"Identity resolution CSV not found: {csv_path}. "
                "Provide --csv or add apps/accounts/data/hr_identity_resolution_review.csv."
            )

        apply = bool(options["apply"])
        if apply:
            self.stdout.write(self.style.WARNING("Applying HR identity resolutions."))
        else:
            self.stdout.write("Dry-run only — no database changes. Pass --apply to create records.")

        try:
            report = run_identity_resolutions(csv_path=csv_path, apply=apply)
        except (FileNotFoundError, ValueError) as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(format_resolution_report(report))
        summary = report.summary
        self.stdout.write("")
        self.stdout.write(
            f"Summary: accepted={summary.accepted_variants}, "
            f"separate_created={summary.separate_profiles_created}, "
            f"skipped={summary.skipped}, conflicts={summary.conflicts}, "
            f"already_applied={summary.already_applied}, failed={summary.failed}"
        )

        if apply:
            roster_path = get_hr_roster_path()
            if roster_path.exists():
                self.stdout.write("")
                self.stdout.write(self.style.SUCCESS("Post-resolution HR reconciliation:"))
                parse_result = parse_hr_roster_workbook(roster_path)
                hr_report = build_hr_reconciliation_report(
                    parse_result,
                    resolution_csv_path=csv_path,
                )
                self.stdout.write(format_hr_reconciliation_report(hr_report))
                hr_summary = hr_report.summary
                self.stdout.write("")
                self.stdout.write(
                    f"HR missing in DB={hr_summary.hr_missing_in_db}; "
                    f"accepted variants={hr_summary.accepted_email_variants}; "
                    f"matched={hr_summary.matched_in_db}"
                )
            else:
                self.stdout.write(
                    self.style.WARNING(
                        f"HR roster not found at {roster_path}; skipped post-resolution reconciliation."
                    )
                )
