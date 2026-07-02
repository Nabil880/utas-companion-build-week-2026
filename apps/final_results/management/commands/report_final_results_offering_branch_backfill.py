"""
Report and optionally backfill FinalResultsOffering.branch for legacy rows.

Does not use catalog Course.branch. Prefers source CDP branch, then matched approved CDP,
then creator StaffProfile.branch.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db.models import Q

from apps.final_results.branch_backfill import (
    find_proposed_duplicate_keys,
    propose_offering_branch_backfill,
)
from apps.final_results.models import FinalResultsOffering


class Command(BaseCommand):
    help = (
        "Report Course Grade Analysis offerings with missing branch; optionally backfill "
        "from source CDP, matched approved CDP, or creator StaffProfile.branch."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Persist proposed branch (and source_cdp when matched) for safe rows only.",
        )

    def handle(self, *args, **options):
        apply = bool(options.get("apply"))
        qs = (
            FinalResultsOffering.objects.filter(Q(branch="") | Q(branch__isnull=True))
            .select_related("course", "created_by", "source_cdp")
            .order_by("id")
        )
        total = qs.count()
        self.stdout.write(f"Offerings with missing branch: {total}")

        proposals: list[tuple[FinalResultsOffering, str]] = []
        unresolved: list[str] = []
        skipped_already = 0

        for offering in qs:
            branch, source_cdp, reason = propose_offering_branch_backfill(offering)
            if reason == "already_set":
                skipped_already += 1
                continue
            if not branch:
                unresolved.append(
                    f"id={offering.pk} course={offering.course.code} "
                    f"term={offering.semester}/{offering.academic_year} reason={reason}"
                )
                continue
            proposals.append((offering, branch))
            cdp_note = f" source_cdp_id={source_cdp.pk}" if source_cdp else ""
            self.stdout.write(
                self.style.SUCCESS(
                    f"{'Would set' if not apply else 'Setting'} id={offering.pk} "
                    f"course={offering.course.code} branch={branch} via={reason}{cdp_note}"
                )
            )

        duplicates = find_proposed_duplicate_keys(proposals)
        if duplicates:
            self.stdout.write("")
            self.stdout.write(self.style.ERROR("Proposed duplicates under new uniqueness key:"))
            for course_id, semester, academic_year, branch, ids in duplicates:
                self.stdout.write(
                    self.style.ERROR(
                        f"  course_id={course_id} {semester}/{academic_year} branch={branch!r} "
                        f"offering_ids={ids}"
                    )
                )
            if apply:
                self.stdout.write(self.style.ERROR("Apply aborted due to duplicate proposals."))
                return

        if apply and proposals and not duplicates:
            for offering, branch in proposals:
                _, source_cdp, _ = propose_offering_branch_backfill(offering)
                offering.branch = branch
                update_fields = ["branch", "updated_at"]
                if source_cdp and not offering.source_cdp_id:
                    offering.source_cdp = source_cdp
                    update_fields.append("source_cdp")
                offering.save(update_fields=update_fields)

        self.stdout.write("")
        self.stdout.write(f"Backfill candidates: {len(proposals)}")
        self.stdout.write(f"Unresolved: {len(unresolved)}")
        for line in unresolved:
            self.stdout.write(self.style.WARNING(line))

        if not apply and proposals and not duplicates:
            self.stdout.write("")
            self.stdout.write("Re-run with --apply to persist backfills.")
