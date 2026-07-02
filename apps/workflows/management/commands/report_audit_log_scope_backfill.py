"""
Report and optionally backfill AuditLog scope_* fields on legacy rows (BS-2C).

Dry-run by default; use --apply to persist safe scope values only.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.workflows.audit_scope_backfill import (
    apply_audit_log_scope_backfill,
    build_audit_log_scope_backfill_report,
)


class Command(BaseCommand):
    help = (
        "Report legacy AuditLog rows missing scope fields; optionally populate "
        "scope_* from safe entity resolution (dry-run by default)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Persist safe scope field updates (default: dry-run).",
        )
        parser.add_argument(
            "--entity-type",
            dest="entity_type",
            default=None,
            help="Limit scan to a single AuditLog.entity_type value.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Maximum number of AuditLog rows to scan (ordered by id).",
        )
        parser.add_argument(
            "--verbose",
            action="store_true",
            help="Print each candidate and unresolved row.",
        )

    def handle(self, *args, **options):
        apply = bool(options.get("apply"))
        entity_type = options.get("entity_type")
        limit = options.get("limit")
        verbose = bool(options.get("verbose"))

        report = build_audit_log_scope_backfill_report(
            entity_type=entity_type,
            limit=limit,
        )

        self.stdout.write(f"Total scanned: {report.total_scanned}")
        self.stdout.write(f"Already scoped: {report.already_scoped}")
        self.stdout.write(f"Candidates: {len(report.candidates)}")
        self.stdout.write(f"Unresolved: {len(report.unresolved)}")
        self.stdout.write(f"Conflicts skipped: {len(report.conflicts)}")

        if report.by_entity_type:
            self.stdout.write("")
            self.stdout.write("By entity_type:")
            for et in sorted(report.by_entity_type):
                buckets = report.by_entity_type[et]
                parts = ", ".join(f"{k}={v}" for k, v in sorted(buckets.items()))
                self.stdout.write(f"  {et}: {parts}")

        if verbose:
            for candidate in report.candidates:
                self.stdout.write(
                    self.style.SUCCESS(
                        f"{'Would update' if not apply else 'Updating'} log_id={candidate.log_id} "
                        f"entity_type={candidate.entity_type} entity_id={candidate.entity_id} "
                        f"fields={sorted(candidate.updates)}"
                    )
                )
            for log_id, et, reason in report.unresolved:
                self.stdout.write(
                    self.style.WARNING(f"Unresolved log_id={log_id} entity_type={et} reason={reason}")
                )
            for log_id, et, reason in report.conflicts:
                self.stdout.write(
                    self.style.WARNING(f"Conflict skipped log_id={log_id} entity_type={et} reason={reason}")
                )

        if apply and report.candidates:
            applied = apply_audit_log_scope_backfill(report)
            self.stdout.write("")
            self.stdout.write(f"Applied updates: {applied}")
        else:
            self.stdout.write("")
            self.stdout.write("DRY RUN — no records updated.")
            if report.candidates:
                self.stdout.write("Re-run with --apply to persist safe scope fields.")
