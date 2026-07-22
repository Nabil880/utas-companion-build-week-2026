"""Verify global per-staff duty ledger for an invigilation cycle."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.exams_invigilation.models import InvigilationCycle, InvigilationDutyLedgerEntry
from apps.exams_invigilation.services.ledger_profile_backfill_services import (
    backfill_ledger_staff_profiles_for_cycle,
    build_supplemental_only_unresolved_table,
    inspect_unresolved_ledger_entries,
    supplemental_unresolved_reason_breakdown,
    unresolved_reason_breakdown,
)
from apps.exams_invigilation.services.staff_duty_ledger_services import (
    build_duty_ledger_summaries_for_cycle,
    duplicate_duty_codes_by_identity,
)
from apps.exams_invigilation.services.staff_duty_review_summary import build_duty_summaries_for_cycle
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key


AHMED_RAW = "Demo Ledger Staff Alpha"
DEMO_ALPHA_RAW = "Mr. Demo Staff Alpha"
AHMED_EXPECTED = {"E46", "C37", "C43", "SRD29", "S18"}
DEMO_ALPHA_EXPECTED = {"M26", "S52", "E59", "M112", "C57"}


class Command(BaseCommand):
    help = "Verify invigilation staff duty ledger counts and key staff fixtures."

    def add_arguments(self, parser):
        parser.add_argument("cycle_id", type=int, help="Invigilation cycle primary key")
        parser.add_argument(
            "--backfill",
            action="store_true",
            help="Run ledger profile backfill before reporting.",
        )
        parser.add_argument(
            "--show-unresolved",
            action="store_true",
            help="List unresolved ledger entries with diagnostic reasons.",
        )
        parser.add_argument(
            "--unresolved-limit",
            type=int,
            default=30,
            help="Maximum unresolved entries to list (default 30).",
        )

    def handle(self, *args, **options):
        cycle = InvigilationCycle.objects.filter(pk=options["cycle_id"]).first()
        if not cycle:
            self.stderr.write(self.style.ERROR(f"Cycle {options['cycle_id']} not found."))
            return

        latest = cycle.extraction_runs.order_by("-run_number").first()
        if not latest:
            self.stderr.write(self.style.ERROR("No extraction run found."))
            return

        if options["backfill"]:
            result = backfill_ledger_staff_profiles_for_cycle(cycle)
            self.stdout.write(
                f"Backfill: scanned={result.scanned} updated={result.updated} "
                f"skipped_allowed={result.skipped_allowed_unresolved} sources={result.by_source}"
            )
            self.stdout.write("")

        ledger_qs = InvigilationDutyLedgerEntry.objects.filter(extraction_run=latest)
        regular = ledger_qs.filter(duty_type=InvigilationDutyLedgerEntry.DUTY_TYPE_REGULAR).count()
        standby = ledger_qs.filter(duty_type=InvigilationDutyLedgerEntry.DUTY_TYPE_STANDBY).count()
        srd = ledger_qs.filter(duty_type=InvigilationDutyLedgerEntry.DUTY_TYPE_SRD).count()
        chart_only = ledger_qs.filter(
            source_section=InvigilationDutyLedgerEntry.SOURCE_CHART,
            duty_type=InvigilationDutyLedgerEntry.DUTY_TYPE_CHART_ONLY,
        ).count()
        special = ledger_qs.filter(
            duty_type__in=[
                InvigilationDutyLedgerEntry.DUTY_TYPE_SPECIAL,
                InvigilationDutyLedgerEntry.DUTY_TYPE_ADMIN,
            ]
        ).count()

        summaries = build_duty_ledger_summaries_for_cycle(cycle)
        review_summaries = build_duty_summaries_for_cycle(cycle)
        identities_with_standby = sum(1 for s in summaries.values() if s.standby_count > 0)
        identities_with_srd = sum(1 for s in summaries.values() if s.srd_count > 0)
        identities_regular_only = sum(
            1
            for s in summaries.values()
            if s.official_duty_count > 0 and s.standby_count == 0 and s.srd_count == 0
        )
        combined = sum(
            1
            for s in summaries.values()
            if s.standby_count > 0 or s.srd_count > 0
        )
        unresolved = ledger_qs.filter(staff_profile__isnull=True).exclude(raw_staff_name="").count()
        duplicates = duplicate_duty_codes_by_identity(cycle)

        inspections = inspect_unresolved_ledger_entries(cycle)
        reason_counts = unresolved_reason_breakdown(inspections)
        blocking_unresolved = sum(1 for item in inspections if item.blocks_confirm)

        mismatches: list[dict] = []
        for key, ledger_summary in summaries.items():
            review = review_summaries.get(key)
            if not review:
                continue
            if review.legacy_assignment_count != ledger_summary.official_duty_count:
                mismatches.append(
                    {
                        "identity": key,
                        "legacy": review.legacy_assignment_count,
                        "ledger": ledger_summary.official_duty_count,
                        "codes": ledger_summary.duty_codes,
                    }
                )
        mismatches.sort(key=lambda item: abs(item["ledger"] - item["legacy"]), reverse=True)

        self.stdout.write(f"Duty ledger — {cycle.display_title} (cycle {cycle.pk}, run {latest.run_number})")
        self.stdout.write(f"Total ledger entries: {ledger_qs.count()}")
        self.stdout.write(f"Regular: {regular}  Standby: {standby}  SRD: {srd}")
        self.stdout.write(f"Chart-only/special/admin: {chart_only + special}")
        self.stdout.write(f"Staff regular-only: {identities_regular_only}")
        self.stdout.write(f"Staff with standby: {identities_with_standby}")
        self.stdout.write(f"Staff with SRD: {identities_with_srd}")
        self.stdout.write(f"Combined supplemental staff: {combined}")
        self.stdout.write(f"Unresolved ledger entries: {unresolved}")
        self.stdout.write(f"Blocking unresolved (need profile review): {blocking_unresolved}")
        self.stdout.write(f"Duplicate duty codes per identity: {len(duplicates)}")
        if reason_counts:
            self.stdout.write("")
            self.stdout.write("Unresolved breakdown by reason:")
            for reason, count in sorted(reason_counts.items(), key=lambda item: (-item[1], item[0])):
                self.stdout.write(f"  - {reason}: {count}")

        supplemental_rows = build_supplemental_only_unresolved_table(cycle)
        supplemental_reasons = supplemental_unresolved_reason_breakdown(supplemental_rows)
        if supplemental_rows:
            self.stdout.write("")
            self.stdout.write(f"Supplemental-only unresolved identities ({len(supplemental_rows)}):")
            if supplemental_reasons:
                self.stdout.write("Grouped by reason:")
                for reason, count in sorted(supplemental_reasons.items(), key=lambda item: (-item[1], item[0])):
                    self.stdout.write(f"  - {reason}: {count}")
            self.stdout.write("")
            self.stdout.write(
                f"{'No.':<4} {'Raw staff name':<42} {'Identity key':<28} {'Codes':<18} "
                f"{'Types':<12} {'Sections':<16} {'Pages':<8} {'Suggested profile':<28} Reason"
            )
            self.stdout.write("-" * 180)
            for row in supplemental_rows:
                suggested = row.suggested_profile_name or "—"
                self.stdout.write(
                    f"{row.number:<4} {row.raw_staff_name[:41]:<42} {row.normalized_identity_key[:27]:<28} "
                    f"{','.join(row.duty_codes)[:17]:<18} {','.join(row.duty_types)[:11]:<12} "
                    f"{','.join(row.source_sections)[:15]:<16} "
                    f"{','.join(str(p) for p in row.source_pages)[:7]:<8} {suggested[:27]:<28} {row.reason}"
                )

        if options["show_unresolved"] and inspections:
            self.stdout.write("")
            self.stdout.write(f"Unresolved ledger entries (up to {options['unresolved_limit']}):")
            for item in inspections[: options["unresolved_limit"]]:
                self.stdout.write(
                    f"  - {item.duty_code} ({item.duty_type}/{item.source_section}) "
                    f"p{item.source_page} {item.raw_staff_name!r}"
                )
                self.stdout.write(
                    f"      identity={item.normalized_identity_key} reason={item.reason} "
                    f"match={item.in_staff_name_match} assign={item.in_assignment} "
                    f"chart={item.in_chart_row} correction={item.has_active_saved_correction} "
                    f"resolve={item.resolve_source or '—'} blocks={item.blocks_confirm}"
                )
                if item.suggested_profile_name:
                    self.stdout.write(f"      suggested={item.suggested_profile_name}")

        self.stdout.write("")
        self.stdout.write("Top review-vs-ledger mismatches (legacy assignment vs official ledger):")
        if not mismatches:
            self.stdout.write("  (none)")
        for item in mismatches[:15]:
            self.stdout.write(
                f"  - {item['identity']}: legacy={item['legacy']} ledger={item['ledger']} "
                f"codes={','.join(item['codes'])}"
            )

        ahmed_key = invigilator_identity_key(AHMED_RAW)
        demo_alpha_key = invigilator_identity_key(DEMO_ALPHA_RAW)
        ahmed = summaries.get(ahmed_key)
        demo_alpha = summaries.get(demo_alpha_key)

        ahmed_entries = list(
            ledger_qs.filter(normalized_identity_key=ahmed_key).values_list(
                "duty_code",
                "staff_profile_id",
            )
        )
        demo_alpha_entries = list(
            ledger_qs.filter(normalized_identity_key=demo_alpha_key).values_list(
                "duty_code",
                "staff_profile_id",
            )
        )

        self.stdout.write("")
        self.stdout.write("Ahmed verification:")
        if ahmed:
            self.stdout.write(
                f"  official={ahmed.official_duty_count} linked={ahmed.linked_schedule_duty_count} "
                f"other={ahmed.other_duty_count} codes={','.join(ahmed.duty_codes)}"
            )
            ahmed_linked = all(profile_id for _code, profile_id in ahmed_entries)
            ahmed_ok = (
                ahmed.official_duty_count == 5
                and AHMED_EXPECTED.issubset(set(ahmed.duty_codes))
                and ahmed.linked_schedule_duty_count == 3
                and ahmed.other_duty_count == 2
                and len(ahmed_entries) >= 5
                and ahmed_linked
            )
            self.stdout.write(
                f"  ledger rows linked={ahmed_linked} entries={len(ahmed_entries)}"
            )
            self.stdout.write(self.style.SUCCESS("  PASS") if ahmed_ok else self.style.WARNING("  CHECK"))
        else:
            self.stdout.write("  (not found in ledger)")

        self.stdout.write("DemoAlpha verification:")
        if demo_alpha:
            self.stdout.write(
                f"  official={demo_alpha.official_duty_count} linked={demo_alpha.linked_schedule_duty_count} "
                f"other={demo_alpha.other_duty_count} codes={','.join(demo_alpha.duty_codes)}"
            )
            demo_alpha_linked = all(profile_id for _code, profile_id in demo_alpha_entries)
            demo_alpha_ok = (
                demo_alpha.official_duty_count == 5
                and set(demo_alpha.duty_codes) == DEMO_ALPHA_EXPECTED
                and len(demo_alpha_entries) >= 5
                and demo_alpha_linked
            )
            self.stdout.write(
                f"  ledger rows linked={demo_alpha_linked} entries={len(demo_alpha_entries)}"
            )
            self.stdout.write(self.style.SUCCESS("  PASS") if demo_alpha_ok else self.style.WARNING("  CHECK"))
        else:
            self.stdout.write("  (not found in ledger)")
