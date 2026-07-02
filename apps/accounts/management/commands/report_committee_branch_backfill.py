"""
Report and optionally normalize Committee.branch values to canonical UtasBranch strings.

Does not merge duplicate committee rows — reports duplicate groups only.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.accounts.committee_branch_backfill import (
    REASON_DUPLICATE_CONFLICT,
    REASON_UNRECOGNIZED,
    apply_committee_branch_backfill,
    build_committee_branch_backfill_report,
)


class Command(BaseCommand):
    help = (
        "Report Committee rows with non-canonical branch values; optionally normalize "
        "recognized branch strings (dry-run by default)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Persist normalized branch for safe rows only (default: dry-run).",
        )

    def handle(self, *args, **options):
        apply = bool(options.get("apply"))
        report = build_committee_branch_backfill_report()

        self.stdout.write(f"Total Committee rows: {report.total}")
        self.stdout.write(f"Already canonical: {report.already_canonical}")
        self.stdout.write(f"Blank branch (skipped): {report.skipped_blank}")
        self.stdout.write(f"Normalization candidates: {len(report.candidates)}")
        self.stdout.write(f"Unresolved: {len(report.unresolved)}")
        self.stdout.write(f"Duplicate groups (casing/spacing only): {len(report.duplicate_groups)}")

        for committee_id, raw, normalized in report.candidates:
            self.stdout.write(
                self.style.SUCCESS(
                    f"{'Would set' if not apply else 'Setting'} committee_id={committee_id} "
                    f"branch={raw!r} -> {normalized!r}"
                )
            )

        for committee_id, raw, reason in report.unresolved:
            label = reason
            if reason == REASON_UNRECOGNIZED:
                label = "unrecognized_branch"
            elif reason == REASON_DUPLICATE_CONFLICT:
                label = "duplicate_conflict"
            self.stdout.write(
                self.style.WARNING(
                    f"Unresolved committee_id={committee_id} branch={raw!r} reason={label}"
                )
            )

        for group in report.duplicate_groups:
            self.stdout.write(
                self.style.WARNING(
                    f"Duplicate group (not merged): committee_ids={group}"
                )
            )

        updated = 0
        if apply and report.candidates:
            updated = apply_committee_branch_backfill(report)

        self.stdout.write("")
        if apply:
            self.stdout.write(f"Updated rows: {updated}")
        else:
            self.stdout.write("DRY RUN — no records updated.")
            if report.candidates:
                self.stdout.write("Re-run with --apply to persist normalizations.")
