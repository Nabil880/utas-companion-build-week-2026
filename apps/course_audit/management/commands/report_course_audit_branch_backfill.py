"""
Report and optionally backfill CourseAuditRequest.branch for legacy rows.

Uses linked CDPDocument.branch only — not catalog Course.branch or StaffProfile.branch.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.course_audit.branch_backfill import (
    REASON_CDP_BRANCH_BLANK,
    REASON_NO_CDP_DOCUMENT,
    apply_course_audit_branch_backfill,
    build_course_audit_branch_backfill_report,
)


class Command(BaseCommand):
    help = (
        "Report Course Audit requests with missing branch; optionally backfill from "
        "linked CDPDocument.branch when present."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Persist branch from linked CDP for safe rows only (default: dry-run).",
        )

    def handle(self, *args, **options):
        apply = bool(options.get("apply"))
        report = build_course_audit_branch_backfill_report()

        self.stdout.write(f"Total CourseAuditRequest rows: {report.total_requests}")
        self.stdout.write(f"Rows with blank branch: {report.blank_branch_count}")
        self.stdout.write(f"Rows already populated: {report.already_populated_count}")
        self.stdout.write(f"Backfill candidates (linked CDP has branch): {len(report.candidates)}")
        self.stdout.write(
            f"Unresolved (CDP missing or CDP branch blank): {len(report.unresolved)}"
        )

        for req_id, branch, cdp_id in report.candidates:
            self.stdout.write(
                self.style.SUCCESS(
                    f"{'Would set' if not apply else 'Setting'} request_id={req_id} "
                    f"branch={branch} cdp_document_id={cdp_id}"
                )
            )

        for req_id, reason in report.unresolved:
            label = reason
            if reason == REASON_NO_CDP_DOCUMENT:
                label = "cdp_document_missing"
            elif reason == REASON_CDP_BRANCH_BLANK:
                label = "cdp_branch_blank"
            self.stdout.write(
                self.style.WARNING(f"Unresolved request_id={req_id} reason={label}")
            )

        updated = 0
        if apply and report.candidates:
            updated = apply_course_audit_branch_backfill(report)

        self.stdout.write("")
        if apply:
            self.stdout.write(f"Updated rows: {updated}")
        else:
            self.stdout.write("DRY RUN — no records updated.")
            if report.candidates:
                self.stdout.write("Re-run with --apply to persist backfills.")
