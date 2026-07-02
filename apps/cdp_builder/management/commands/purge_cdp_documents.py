"""
Destructive maintenance: purge all CDPDocument rows and directly related CDP records.

Dry-run (no changes):
  docker compose exec web python manage.py purge_cdp_documents --dry-run

Actual delete:
  docker compose exec web python manage.py purge_cdp_documents --confirm-delete-all-cdps
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from apps.cdp_builder.cdp_purge import build_cdp_purge_plan, execute_cdp_purge


class Command(BaseCommand):
    help = (
        "Purge all CDPDocument records and directly related CDP workflow/AI/signoff/export data. "
        "Requires --dry-run or --confirm-delete-all-cdps."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report counts only; no database or file changes.",
        )
        parser.add_argument(
            "--confirm-delete-all-cdps",
            action="store_true",
            help="Permanently delete all CDP documents and related CDP-owned records.",
        )

    def handle(self, *args, **options):
        dry_run = bool(options["dry_run"])
        confirm = bool(options["confirm_delete_all_cdps"])

        if dry_run and confirm:
            raise CommandError(
                "Pass only one of --dry-run or --confirm-delete-all-cdps, not both."
            )
        if not dry_run and not confirm:
            raise CommandError(
                "Refusing to run without an explicit mode.\n"
                "  Dry run:  python manage.py purge_cdp_documents --dry-run\n"
                "  Delete:   python manage.py purge_cdp_documents --confirm-delete-all-cdps"
            )

        plan = build_cdp_purge_plan()
        self.stdout.write("CDP Builder purge inventory")
        self.stdout.write("=" * 40)
        for line in plan.as_summary_lines():
            self.stdout.write(line)
        self.stdout.write("")

        if dry_run:
            self.stdout.write(
                self.style.WARNING(
                    "DRY RUN — no CDPDocument rows or related CDP records were deleted."
                )
            )
            if plan.audit_logs == 0 and plan.document_total:
                self.stdout.write(
                    "Note: no safely identifiable CDP AuditLog rows matched entity filters."
                )
            return

        if plan.document_total == 0:
            self.stdout.write(self.style.SUCCESS("Nothing to delete."))
            return

        result = execute_cdp_purge(delete_files=True)
        self.stdout.write(self.style.SUCCESS("Transaction completed."))
        self.stdout.write(f"Deleted CDPDocument: {result.deleted_documents}")
        self.stdout.write(f"Deleted CDPSignOff: {result.deleted_signoffs}")
        self.stdout.write(f"Deleted CDPAIReviewJob: {result.deleted_ai_jobs}")
        self.stdout.write(f"Deleted CDPAIReviewBaseline: {result.deleted_ai_baselines}")
        self.stdout.write(f"Deleted CDPAIApprovalReview: {result.deleted_approval_ai_reviews}")
        self.stdout.write(f"Deleted WorkflowInstance: {result.deleted_workflow_instances}")
        self.stdout.write(f"Deleted Workflow Task: {result.deleted_workflow_tasks}")
        self.stdout.write(f"Deleted Artifact: {result.deleted_artifacts}")
        self.stdout.write(f"Deleted AuditLog: {result.deleted_audit_logs}")
        self.stdout.write(
            f"CourseAuditRequest links cleared (SET_NULL): {result.course_audit_links_cleared}"
        )
        self.stdout.write(
            f"Artifact files deleted: {result.artifact_files_deleted}; "
            f"skipped: {result.artifact_files_skipped}"
        )
        if result.skipped_uncertain:
            self.stdout.write("Skipped uncertain items:")
            for item in result.skipped_uncertain:
                self.stdout.write(f"  - {item}")
        self.stdout.write(f"CDPTemplate preserved: {plan.cdp_templates}")
