"""Verify saved staff-name mappings apply correctly after extraction (INVIG-1V smoke)."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import StaffProfile
from apps.exams_invigilation.models import (
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationStaffNameAlias,
    InvigilationStaffNameMatch,
)
from apps.exams_invigilation.parser.staff_name_fragment_guard import assess_invigilator_raw_name
from apps.exams_invigilation.services import staff_alias_services, staff_matching_review_services
from apps.exams_invigilation.services.saved_mapping_readiness import build_saved_mapping_extraction_diagnostic
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key

User = get_user_model()

DEMO_CLEANUP_RAW = "Mr. Demo Korian Vela Alphara"
DEMO_CLEANUP_EMAIL = "demo.cleanup@example.com"
DEMO_ALPHA_RAW = "Mr. Demo Staff Alpha"
DEMO_FRAGMENT_RAW = "DemoFragment"
DIDI_RAW = "didi Mr. Demo Staff Epsilon"


class Command(BaseCommand):
    help = (
        "Smoke-check saved staff-name mapping behaviour for a calibrated cycle "
        "(sync + auto-apply verification, no re-extraction)."
    )

    def add_arguments(self, parser):
        parser.add_argument("cycle_id", type=int, help="Invigilation cycle primary key.")
        parser.add_argument(
            "--replay-auto-apply",
            action="store_true",
            help="Re-run sync + auto-apply (writes DB updates and audit).",
        )

    def handle(self, *args, **options):
        cycle_id = options["cycle_id"]
        try:
            cycle = InvigilationCycle.objects.get(pk=cycle_id)
        except InvigilationCycle.DoesNotExist as exc:
            raise CommandError(f"Invigilation cycle {cycle_id} was not found.") from exc

        actor = User.objects.filter(is_superuser=True, is_active=True).order_by("pk").first()
        if options["replay_auto_apply"]:
            if not actor:
                raise CommandError("No active superuser available for replay.")
            staff_matching_review_services.sync_staff_name_matches_for_cycle(cycle)
            staff_alias_services.apply_saved_aliases_to_cycle(
                user=actor,
                cycle=cycle,
                auto_apply=True,
            )
            self.stdout.write(self.style.WARNING("Replayed sync + auto-apply (DB updated)."))

        readiness = staff_matching_review_services.compute_publish_readiness(cycle)
        diagnostic = build_saved_mapping_extraction_diagnostic(cycle)
        self.stdout.write(f"Saved mapping smoke — {cycle.display_title} (cycle {cycle.pk})")
        self.stdout.write(f"Operational readiness: {readiness.operational_readiness_label}")
        self.stdout.write(
            f"Recognized={readiness.staff_recognized_count} "
            f"Unresolved={readiness.new_or_unresolved_count} "
            f"Fragments={readiness.fragments_suppressed_count} "
            f"Conflicted={readiness.conflicted_corrections_count}"
        )
        self.stdout.write(
            f"Remaining unresolved names={readiness.remaining_unresolved_count} "
            f"Bulk-ready={readiness.bulk_ready_count} "
            f"Saved corrections applied={readiness.aliases_applied_to_cycle_count}"
        )
        self.stdout.write("")
        self.stdout.write("Diagnostic breakdown:")
        self.stdout.write(f"  Unique raw identities: {diagnostic.unique_raw_identities}")
        self.stdout.write(f"  Resolved by saved correction: {diagnostic.resolved_by_saved_correction}")
        self.stdout.write(f"  Resolved by parse-time: {diagnostic.resolved_by_parse_time}")
        self.stdout.write(f"  Manual/bulk confirmed: {diagnostic.resolved_manual_or_bulk}")
        self.stdout.write(f"  Real unresolved identities: {diagnostic.real_unresolved_identities}")
        self.stdout.write(f"  Suppressed fragments: {diagnostic.suppressed_fragments}")
        self.stdout.write(f"  Conflicted inactive corrections: {diagnostic.conflicted_inactive_corrections}")
        self.stdout.write(f"  Assignments with profile: {diagnostic.assignments_with_profile}")
        self.stdout.write(
            f"  Assignments without profile (active): {diagnostic.assignments_without_profile_active}"
        )
        self.stdout.write(f"  Stale unresolved match rows: {diagnostic.stale_unresolved_match_rows}")
        self.stdout.write(
            f"  Correction applied but match row not updated: "
            f"{diagnostic.correction_applied_match_not_updated}"
        )
        self.stdout.write("")

        checks: list[tuple[str, bool, str]] = []

        demo_fragment_assessment = assess_invigilator_raw_name(DEMO_FRAGMENT_RAW)
        checks.append(
            (
                "DemoFragment parser fragment",
                demo_fragment_assessment.action == "QUARANTINE",
                demo_fragment_assessment.reason,
            )
        )
        demo_fragment_match = InvigilationStaffNameMatch.objects.filter(
            cycle=cycle, raw_name=DEMO_FRAGMENT_RAW
        ).first()
        checks.append(
            (
                "DemoFragment match quarantined",
                bool(
                    demo_fragment_match
                    and demo_fragment_match.status == InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED
                    and "FRAGMENT_QUARANTINED" in (demo_fragment_match.remarks or "")
                ),
                demo_fragment_match.status if demo_fragment_match else "no match row",
            )
        )

        didi_assessment = assess_invigilator_raw_name(DIDI_RAW)
        checks.append(
            (
                "didi polluted name cleaned",
                didi_assessment.action == "CLEAN",
                didi_assessment.effective_name,
            )
        )

        demo_alpha_profile = StaffProfile.objects.filter(pk=1).first()
        demo_alpha_assign = InvigilationAssignment.objects.filter(
            cycle=cycle, staff_name_raw=DEMO_ALPHA_RAW, staff_profile_id=1
        ).exists()
        checks.append(
            (
                "DemoAlpha mapped",
                bool(demo_alpha_profile and demo_alpha_assign),
                demo_alpha_profile.email if demo_alpha_profile else "profile missing",
            )
        )

        demo_cleanup_profile = StaffProfile.objects.filter(email__iexact=DEMO_CLEANUP_EMAIL).first()
        demo_cleanup_match = InvigilationStaffNameMatch.objects.filter(
            cycle=cycle, raw_name=DEMO_CLEANUP_RAW
        ).first()
        checks.append(
            (
                "DemoCleanup Teams-verified link",
                bool(
                    demo_cleanup_profile
                    and demo_cleanup_match
                    and demo_cleanup_match.staff_profile_id == demo_cleanup_profile.pk
                ),
                demo_cleanup_profile.name if demo_cleanup_profile else "profile missing",
            )
        )

        conflicted = InvigilationStaffNameAlias.objects.filter(
            raw_name=DEMO_CLEANUP_RAW,
            status=InvigilationStaffNameAlias.STATUS_CONFLICTED,
        ).exists()
        active_demo_cleanup = InvigilationStaffNameAlias.objects.filter(
            normalized_name=invigilator_identity_key(DEMO_CLEANUP_RAW),
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
            staff_profile__email__iexact=DEMO_CLEANUP_EMAIL,
        ).exists()
        checks.append(
            (
                "UnrelatedProfile conflict preserved; VerifiedProfile active",
                conflicted and active_demo_cleanup,
                f"conflicted={conflicted} active_verified_profile={active_demo_cleanup}",
            )
        )

        passed = 0
        for label, ok, detail in checks:
            status = self.style.SUCCESS("PASS") if ok else self.style.ERROR("FAIL")
            self.stdout.write(f"{status} {label}: {detail}")
            if ok:
                passed += 1

        self.stdout.write("")
        self.stdout.write(f"Checks passed: {passed}/{len(checks)}")
        if passed != len(checks):
            raise CommandError("Saved mapping smoke checks failed.")
