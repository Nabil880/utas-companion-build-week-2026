from pathlib import Path

from django.core.management.base import BaseCommand

from apps.accounts.committee_missing_profiles_export import (
    DEFAULT_EXPORT_FILENAME,
    export_missing_profiles_template,
)
from apps.accounts.committee_seed import eece_muscat_s2_2526


class Command(BaseCommand):
    help = (
        "Export a CSV intake template for missing committee-related StaffProfiles "
        "(unit membership readiness by default; no database writes)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--output",
            dest="output",
            default="",
            help=f"Output CSV path (default: tmp/{DEFAULT_EXPORT_FILENAME} under project root).",
        )
        parser.add_argument(
            "--include-coordinators",
            action="store_true",
            help="Also export missing unique people who appear only as coordinators.",
        )
        parser.add_argument(
            "--include-lab-incharges",
            action="store_true",
            help="Also export missing unique people who appear only as lab in-charges.",
        )

    def handle(self, *args, **options):
        output_path = Path(options["output"]) if options["output"] else None
        result = export_missing_profiles_template(
            eece_muscat_s2_2526,
            output_path=output_path,
            include_coordinators=options["include_coordinators"],
            include_lab_incharges=options["include_lab_incharges"],
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Exported {result.exported_count} missing unique profile row(s) to {result.output_path}"
            )
        )
        self.stdout.write(
            "Excluded from default export: "
            f"department-level unique people={result.excluded_department_level_count}, "
            f"coordinator/lab-only unique people={result.excluded_coordinator_lab_count}"
        )
        self.stdout.write(
            "Fill email, designation, and office before any future import. "
            "Do not edit source_name unless correcting an intentional typo."
        )
