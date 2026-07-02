"""
Report legacy CertificateRequest rows with blank branch_snapshot (BS-5D).

Dry-run by default. --apply updates only automatic candidates with an explicit
trusted source on the request model. Creator StaffProfile.branch is reported
as manual review only and is not auto-applied.

Historical AuditLog rows are not rewritten by this command. After branch_snapshot
is corrected manually, ops may run report_audit_log_scope_backfill separately.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.certificates.branch_backfill import (
    apply_certificates_branch_backfill,
    build_certificates_branch_backfill_report,
)


class Command(BaseCommand):
    help = (
        "Report CertificateRequest rows with blank branch_snapshot; optionally "
        "populate only when an explicit trusted source exists (dry-run default)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Persist safe automatic branch_snapshot updates (default: dry-run).",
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
            help="Maximum requests to scan (ordered by id).",
        )

    def handle(self, *args, **options):
        apply = bool(options.get("apply"))
        verbose = bool(options.get("verbose"))
        limit = options.get("limit")

        report = build_certificates_branch_backfill_report(limit=limit)

        self.stdout.write(f"Total requests inspected: {report.requests_scanned}")
        self.stdout.write(f"Already populated: {report.already_populated}")
        self.stdout.write(f"Blank branch_snapshot requests: {report.blank_branch_requests}")
        self.stdout.write(f"Eligible automatic candidates: {len(report.candidates)}")
        self.stdout.write(f"Manual review candidates: {len(report.manual_review)}")
        self.stdout.write(f"Unresolved: {len(report.unresolved)}")
        self.stdout.write(f"Invalid existing branch: {report.invalid_existing_branch}")
        self.stdout.write(f"Conflicts skipped: {len(report.conflicts)}")
        self.stdout.write(f"Generated files attached (scanned rows): {report.generated_files_attached}")
        self.stdout.write(
            "Recipients affected indirectly (manual review + auto candidates): "
            f"{report.recipients_affected_if_applied}"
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
                        f"CertificateRequest id={candidate.pk} "
                        f"ref={candidate.reference!r} branch={candidate.branch} "
                        f"source={candidate.source}"
                    )
                )
            for item in report.manual_review:
                self.stdout.write(
                    self.style.WARNING(
                        f"Manual review CertificateRequest id={item.pk} "
                        f"ref={item.reference!r} suggested_branch={item.suggested_branch} "
                        f"creator_id={item.created_by_id} recipients={item.recipient_count} "
                        f"generated_files={item.generated_file_count} reason={item.detail}"
                    )
                )
            for pk, reason in report.unresolved:
                self.stdout.write(
                    self.style.WARNING(
                        f"Unresolved CertificateRequest id={pk} reason={reason}"
                    )
                )
            for pk, reason in report.conflicts:
                self.stdout.write(
                    self.style.WARNING(
                        f"Conflict skipped CertificateRequest id={pk} reason={reason}"
                    )
                )

        if apply and report.candidates:
            applied = apply_certificates_branch_backfill(report)
            self.stdout.write("")
            self.stdout.write(f"Requests updated: {applied}")
        else:
            self.stdout.write("")
            if apply:
                self.stdout.write("Requests updated: 0")
            else:
                self.stdout.write("DRY RUN — no records updated.")
            if not report.candidates:
                self.stdout.write(
                    "No safe automatic candidates. Manual correction is required "
                    "for unresolved and manual-review requests."
                )
            elif not apply:
                self.stdout.write(
                    "Re-run with --apply to persist safe automatic branch_snapshot values."
                )

        self.stdout.write("")
        self.stdout.write(
            "Note: this command does not rewrite AuditLog rows. After branch_snapshot "
            "is corrected, optionally run: "
            "python manage.py report_audit_log_scope_backfill "
            "(review dry-run/verbose before --apply)."
        )
