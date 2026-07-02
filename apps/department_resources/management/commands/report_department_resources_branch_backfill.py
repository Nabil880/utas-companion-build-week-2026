"""
Report legacy DepartmentResourceSection rows with blank branch (BS-4D).

Dry-run by default. --apply updates only automatic candidates with an explicit
trusted source on the section model. Creator StaffProfile.branch is reported
as manual review only and is not auto-applied.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.department_resources.branch_backfill import (
    apply_department_resources_branch_backfill,
    build_department_resources_branch_backfill_report,
)


class Command(BaseCommand):
    help = (
        "Report DepartmentResourceSection rows with blank branch; optionally "
        "populate only when an explicit trusted source exists (dry-run default)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Persist safe automatic branch updates (default: dry-run).",
        )
        parser.add_argument(
            "--verbose",
            action="store_true",
            help="Print each candidate, manual-review, unresolved, and conflict row.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Maximum sections to scan (ordered by id).",
        )

    def handle(self, *args, **options):
        apply = bool(options.get("apply"))
        verbose = bool(options.get("verbose"))
        limit = options.get("limit")

        report = build_department_resources_branch_backfill_report(limit=limit)

        self.stdout.write(f"Total sections inspected: {report.sections_scanned}")
        self.stdout.write(f"Already populated: {report.already_populated}")
        self.stdout.write(f"Blank/null branch sections: {report.blank_branch_sections}")
        self.stdout.write(f"Eligible automatic candidates: {len(report.candidates)}")
        self.stdout.write(f"Manual review candidates: {len(report.manual_review)}")
        self.stdout.write(f"Unresolved: {len(report.unresolved)}")
        self.stdout.write(f"Invalid existing branch: {report.invalid_existing_branch}")
        self.stdout.write(f"Conflicts skipped: {len(report.conflicts)}")
        self.stdout.write(
            "Documents affected indirectly (manual review + auto candidates): "
            f"{report.documents_affected_if_applied}"
        )

        if report.by_bucket:
            self.stdout.write("")
            self.stdout.write("By bucket:")
            for bucket in sorted(report.by_bucket):
                self.stdout.write(f"  {bucket}: {report.by_bucket[bucket]}")

        if verbose:
            for candidate in report.candidates:
                self.stdout.write(
                    self.style.SUCCESS(
                        f"{'Would update' if not apply else 'Updating'} "
                        f"DepartmentResourceSection id={candidate.pk} "
                        f"title={candidate.title!r} branch={candidate.branch} "
                        f"source={candidate.source}"
                    )
                )
            for item in report.manual_review:
                self.stdout.write(
                    self.style.WARNING(
                        f"Manual review DepartmentResourceSection id={item.pk} "
                        f"title={item.title!r} suggested_branch={item.suggested_branch} "
                        f"creator_id={item.created_by_id} documents={item.document_count} "
                        f"reason={item.detail}"
                    )
                )
            for pk, reason in report.unresolved:
                self.stdout.write(
                    self.style.WARNING(
                        f"Unresolved DepartmentResourceSection id={pk} reason={reason}"
                    )
                )
            for pk, reason in report.conflicts:
                self.stdout.write(
                    self.style.WARNING(
                        f"Conflict skipped DepartmentResourceSection id={pk} reason={reason}"
                    )
                )

        if apply and report.candidates:
            applied = apply_department_resources_branch_backfill(report)
            self.stdout.write("")
            self.stdout.write(f"Sections updated: {applied}")
        else:
            self.stdout.write("")
            if apply:
                self.stdout.write("Sections updated: 0")
            else:
                self.stdout.write("DRY RUN — no records updated.")
            if not report.candidates:
                self.stdout.write(
                    "No safe automatic candidates. Manual correction is required "
                    "for unresolved and manual-review sections."
                )
            elif not apply:
                self.stdout.write(
                    "Re-run with --apply to persist safe automatic branch values."
                )
