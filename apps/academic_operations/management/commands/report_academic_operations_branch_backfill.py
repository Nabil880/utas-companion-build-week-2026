"""
Report and optionally backfill blank target_branch on Academic Operations records (BS-3D).

Dry-run by default; use --apply to stamp branch from creator StaffProfile.branch only.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.academic_operations.branch_backfill import (
    apply_academic_operations_branch_backfill,
    build_academic_operations_branch_backfill_report,
)


class Command(BaseCommand):
    help = (
        "Report legacy OperationsTask / OperationsTaskTemplate rows with blank "
        "target_branch; optionally populate from creator StaffProfile.branch "
        "(dry-run by default)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Persist safe target_branch updates (default: dry-run).",
        )
        parser.add_argument(
            "--verbose",
            action="store_true",
            help="Print each candidate, unresolved, conflict, and invalid row.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Maximum rows to scan per model (ordered by id).",
        )
        parser.add_argument(
            "--model",
            choices=("all", "task", "template"),
            default="all",
            help="Limit scan to tasks, templates, or both (default: all).",
        )

    def handle(self, *args, **options):
        apply = bool(options.get("apply"))
        verbose = bool(options.get("verbose"))
        limit = options.get("limit")
        model = options.get("model") or "all"

        report = build_academic_operations_branch_backfill_report(
            model=model,
            limit=limit,
        )

        self.stdout.write(f"Total scanned: {report.total_scanned}")
        self.stdout.write(f"Tasks scanned: {report.tasks_scanned}")
        self.stdout.write(f"Templates scanned: {report.templates_scanned}")
        self.stdout.write(f"Already populated: {report.already_populated}")
        self.stdout.write(f"Invalid existing branch: {report.invalid_existing_branch}")
        self.stdout.write(f"Candidates: {len(report.candidates)}")
        self.stdout.write(f"Unresolved: {len(report.unresolved)}")
        self.stdout.write(f"Conflicts skipped: {len(report.conflicts)}")

        if report.by_model:
            self.stdout.write("")
            self.stdout.write("By model:")
            for model_label in sorted(report.by_model):
                buckets = report.by_model[model_label]
                parts = ", ".join(f"{k}={v}" for k, v in sorted(buckets.items()))
                self.stdout.write(f"  {model_label}: {parts}")

        if verbose:
            for candidate in report.candidates:
                self.stdout.write(
                    self.style.SUCCESS(
                        f"{'Would update' if not apply else 'Updating'} "
                        f"{candidate.model_label} id={candidate.pk} "
                        f"title={candidate.title!r} "
                        f"target_branch={candidate.target_branch} "
                        f"(creator_id={candidate.created_by_id})"
                    )
                )
            for model_label, pk, reason in report.unresolved:
                self.stdout.write(
                    self.style.WARNING(
                        f"Unresolved {model_label} id={pk} reason={reason}"
                    )
                )
            for model_label, pk, reason in report.conflicts:
                self.stdout.write(
                    self.style.WARNING(
                        f"Conflict skipped {model_label} id={pk} reason={reason}"
                    )
                )

        if apply and report.candidates:
            applied = apply_academic_operations_branch_backfill(report)
            self.stdout.write("")
            self.stdout.write(f"Applied updates: {applied}")
        else:
            self.stdout.write("")
            self.stdout.write("DRY RUN — no records updated.")
            if report.candidates:
                self.stdout.write("Re-run with --apply to persist safe target_branch values.")
