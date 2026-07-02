"""Apply verified supplemental-only staff profile mappings (INVIG-1Z-D)."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.exams_invigilation.models import InvigilationCycle
from apps.exams_invigilation.services import staff_matching_review_services
from apps.exams_invigilation.services.ledger_profile_backfill_services import (
    counting_unresolved_ledger_entries_needing_review,
)
from apps.exams_invigilation.services.supplemental_staff_resolution_services import (
    resolve_cycle_supplemental_staff,
)


class Command(BaseCommand):
    help = "Resolve verified supplemental-only invigilation staff identities for a cycle."

    def add_arguments(self, parser):
        parser.add_argument("cycle_id", type=int)
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Apply mappings (default is dry-run preview).",
        )
        parser.add_argument(
            "--skip-ledger-rebuild",
            action="store_true",
            help="Skip supplemental ledger rebuild from PDF before applying mappings.",
        )

    def handle(self, *args, **options):
        cycle = InvigilationCycle.objects.get(pk=options["cycle_id"])
        dry_run = not options["apply"]
        actor = None
        if options["apply"]:
            from django.contrib.auth import get_user_model

            User = get_user_model()
            actor = User.objects.filter(is_superuser=True).order_by("pk").first()

        report = resolve_cycle_supplemental_staff(
            cycle,
            actor=actor,
            dry_run=dry_run,
            rebuild_ledger_from_pdf=not options["skip_ledger_rebuild"],
        )

        mode = "DRY-RUN" if dry_run else "APPLIED"
        self.stdout.write(f"{mode} — {report.cycle_title} (cycle {report.cycle_id})")
        if report.ledger_rebuilt:
            self.stdout.write("Supplemental ledger rebuilt from PDF (slash-split applied).")
        if report.combined_rows_split:
            self.stdout.write(f"Combined supplemental rows split: {report.combined_rows_split}")

        for row in report.rows:
            self.stdout.write(
                f"  {row.raw_name} → profile {row.profile_id or '—'} ({row.profile_name or 'missing'}) "
                f"codes={','.join(row.duty_codes)} alias={row.alias_id or '—'} "
                f"ledger={row.ledger_entries_updated} created={row.profile_created}"
            )

        if not dry_run:
            readiness = staff_matching_review_services.compute_publish_readiness(cycle)
            unresolved = counting_unresolved_ledger_entries_needing_review(cycle)
            self.stdout.write(f"Parsed duties needing profile: {readiness.parsed_duties_needing_profile_count}")
            self.stdout.write(f"Blocking unresolved ledger entries: {unresolved}")
            self.stdout.write(f"Operational readiness: {readiness.operational_readiness_label}")
