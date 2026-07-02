from django.core.management.base import BaseCommand, CommandError

from apps.exams_invigilation.staff_profile_reconciliation import (
    default_input_path,
    format_reconciliation_report,
    format_verbose_report,
    run_staff_profile_reconciliation,
)


class Command(BaseCommand):
    help = (
        "Reconcile Teams-derived staff export against User/StaffProfile records for "
        "Exams & Invigilation Duties. Dry-run by default; pass --apply to create records."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "input_file",
            nargs="?",
            default="",
            help="Path to Teams staff export text file (default: staff_profile_reconciliation_input.txt).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Explicit dry-run (default when --apply is not passed).",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Create missing User + StaffProfile records after a clean review.",
        )
        parser.add_argument(
            "--overwrite-existing",
            action="store_true",
            help="Allow updating existing StaffProfile fields when user already exists.",
        )
        parser.add_argument(
            "--verbose",
            action="store_true",
            help="Print detailed matched-by-email, safe-create, and manual-review tables.",
        )
        parser.add_argument(
            "--only-safe",
            action="store_true",
            default=False,
            help="With --apply, create only SAFE_TO_CREATE rows (default apply behavior).",
        )
        parser.add_argument(
            "--include-missing-profile",
            action="store_true",
            help="With --apply, also create StaffProfile rows for users missing a profile.",
        )

    def handle(self, *args, **options):
        input_path = default_input_path(options["input_file"] or None)
        if not input_path.exists():
            raise CommandError(f"Input file not found: {input_path}")

        apply = bool(options["apply"])
        only_safe = True
        if apply and options["include_missing_profile"]:
            only_safe = False
        elif apply and options["only_safe"]:
            only_safe = True

        if apply:
            mode = "SAFE_TO_CREATE only" if only_safe else "SAFE_TO_CREATE and MISSING_PROFILE"
            self.stdout.write(
                self.style.WARNING(f"Applying staff profile reconciliation ({mode}).")
            )
        else:
            self.stdout.write("Dry-run only — no database changes. Pass --apply to create records.")

        report = run_staff_profile_reconciliation(
            input_path=input_path,
            apply=apply,
            overwrite_existing=bool(options["overwrite_existing"]),
            only_safe=only_safe if apply else True,
        )
        self.stdout.write(format_reconciliation_report(report))

        if options["verbose"]:
            self.stdout.write("")
            self.stdout.write(format_verbose_report(report))

        summary = report.summary
        self.stdout.write("")
        self.stdout.write(
            f"Summary: parsed={summary.total_entries_parsed}, matched_email={summary.matched_by_email}, "
            f"matched_name={summary.matched_by_name}, safe_to_create={summary.safe_to_create}, "
            f"manual_review={summary.needs_manual_review}, duplicates={summary.possible_duplicates}, "
            f"created={summary.created}, skipped_conflict={summary.skipped_conflict}"
        )

        if apply and summary.needs_manual_review > 0:
            self.stdout.write(
                self.style.WARNING(
                    "Some rows still need manual review. Review the report before relying on new profiles."
                )
            )
