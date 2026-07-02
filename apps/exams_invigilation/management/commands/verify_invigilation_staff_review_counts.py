"""Verify staff matching review duty counts and resolved-row display."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.exams_invigilation.models import InvigilationCycle, InvigilationStaffNameMatch, StaffDutyChartRow
from apps.exams_invigilation.services import staff_alias_services, staff_matching_review_services
from apps.exams_invigilation.services.staff_duty_review_summary import build_duty_summaries_for_cycle
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key


class Command(BaseCommand):
    help = "Verify staff matching review duty counts and resolved-row display for a cycle."

    def add_arguments(self, parser):
        parser.add_argument("cycle_id", type=int, help="Invigilation cycle primary key")

    def handle(self, *args, **options):
        cycle = InvigilationCycle.objects.filter(pk=options["cycle_id"]).first()
        if not cycle:
            self.stderr.write(self.style.ERROR(f"Cycle {options['cycle_id']} not found."))
            return

        latest = cycle.extraction_runs.order_by("-run_number").first()
        duty_summaries = build_duty_summaries_for_cycle(cycle)
        review_result = staff_matching_review_services.build_staff_matching_review(cycle)
        readiness = staff_matching_review_services.compute_publish_readiness(cycle)

        chart_keys: set[str] = set()
        if latest:
            for chart_row in StaffDutyChartRow.objects.filter(extraction_run=latest).exclude(staff_name_raw=""):
                chart_keys.add(invigilator_identity_key(chart_row.staff_name_raw))

        all_rows = review_result.all_rows
        chart_backed = sum(
            1 for row in review_result.normal_rows
            if invigilator_identity_key(row.raw_name) in chart_keys
        )
        schedule_only = len(review_result.normal_rows) - chart_backed
        suppressed = len(review_result.suppressed_fragment_rows)

        alias_pending_db = InvigilationStaffNameMatch.objects.filter(
            cycle=cycle,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
            auto_match_status="ALIAS_MATCHED",
        ).count()

        display_invalid = sum(
            1 for row in review_result.normal_rows
            if staff_alias_services.is_saved_correction_resolved(
                InvigilationStaffNameMatch.objects.filter(pk=row.match_record_id).first()
            )
            and row.requires_manual_review
        )

        mismatches: list[dict] = []
        for row in review_result.normal_rows:
            key = invigilator_identity_key(row.raw_name)
            if key not in chart_keys:
                continue
            summary = duty_summaries.get(key)
            if not summary or not summary.is_chart_backed:
                continue
            if row.assignment_count != summary.official_duty_count:
                mismatches.append(
                    {
                        "raw_name": row.raw_name,
                        "profile_name": row.staff_profile_name,
                        "official": summary.official_duty_count,
                        "old_displayed": row.assignment_count,
                        "codes": summary.duty_codes,
                        "linked": summary.linked_schedule_duty_count,
                    }
                )

        mismatches.sort(key=lambda item: abs(item["official"] - item["old_displayed"]), reverse=True)

        self.stdout.write(f"Staff review counts — {cycle.display_title} (cycle {cycle.pk})")
        self.stdout.write(f"Operational readiness: {readiness.operational_readiness_label}")
        self.stdout.write(
            f"Recognized={readiness.staff_recognized_count} "
            f"Unresolved={readiness.new_or_unresolved_count} "
            f"Fragments={readiness.fragments_suppressed_count}"
        )
        self.stdout.write("")
        self.stdout.write(f"Total review rows: {len(all_rows)}")
        self.stdout.write(f"Normal review rows: {len(review_result.normal_rows)}")
        self.stdout.write(f"Chart-backed (normal): {chart_backed}")
        self.stdout.write(f"Schedule-only (normal): {schedule_only}")
        self.stdout.write(f"Suppressed fragments: {suppressed}")
        self.stdout.write(f"Legacy assignment vs official chart mismatches: {len(mismatches)}")
        self.stdout.write(f"ALIAS_MATCHED/PENDING (DB): {alias_pending_db}")
        self.stdout.write(f"Display-invalid (resolved but manual controls): {display_invalid}")
        self.stdout.write("")
        self.stdout.write("Top mismatches (legacy assignment count vs official chart duty count):")
        if not mismatches:
            self.stdout.write("  (none)")
        for item in mismatches[:20]:
            self.stdout.write(
                f"  - {item['raw_name']} → {item['profile_name'] or '—'}: "
                f"official={item['official']} old={item['old_displayed']} "
                f"codes={','.join(item['codes'])} linked={item['linked']}"
            )

        if display_invalid:
            self.stderr.write(self.style.ERROR("FAIL: resolved rows still require manual review"))
            return
        self.stdout.write(self.style.SUCCESS("PASS: no display-invalid resolved rows"))
