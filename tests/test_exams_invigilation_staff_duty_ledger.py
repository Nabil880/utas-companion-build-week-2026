"""INVIG-1Z: global per-staff duty ledger."""

from __future__ import annotations

from datetime import date, time
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.exams_invigilation.models import (
    ExamDuty,
    ExamSession,
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationDutyLedgerEntry,
    InvigilationStaffNameAlias,
    InvigilationStaffNameMatch,
    PdfExtractionRun,
    StaffDutyChartCell,
    StaffDutyChartRow,
)
from apps.exams_invigilation.parser.duty_code_classifier import CLASS_REGULAR_EXAM_INDEX, CLASS_STANDBY_DUTY
from apps.exams_invigilation.parser.supplemental_duty_parser import SupplementalDutyEntry
from apps.exams_invigilation.services import (
    query_services,
    staff_alias_services,
    staff_matching_review_services,
)
from apps.exams_invigilation.services.ledger_persistence_services import (
    persist_duty_ledger_for_extraction,
    update_ledger_staff_profiles_for_identity,
)
from apps.exams_invigilation.services.staff_duty_ledger_services import (
    build_duty_ledger_summaries_for_cycle,
    official_duty_summary_for_identity,
)
from apps.exams_invigilation.services.staff_duty_review_summary import build_duty_summaries_for_cycle
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key
from tests.test_exams_invigilation_permissions import SHARED_BRANCH, SHARED_UNIT, _create_ac_head_user

User = get_user_model()

AHMED_RAW = "Demo Ledger Staff Alpha"
AHMED_CODES = ["E46", "C37", "C43"]
DEMO_ALPHA_CODES = ["M26", "S52", "E59", "M112", "C57"]


class StaffDutyLedgerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_ledger_head")
        cls.role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.cycle = InvigilationCycle.objects.create(
            title="Ledger test cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.head,
            status=InvigilationCycle.STATUS_EXTRACTED,
        )
        cls.extraction_run = PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
            blocking_issue_count=0,
        )
        cls.session = ExamSession.objects.create(
            cycle=cls.cycle,
            exam_day="Monday",
            exam_date=date(2026, 6, 1),
            start_time=time(9, 0),
            sort_key="2026-06-01T09:00",
        )

    def _create_assignment(self, *, code: str, staff_name: str, profile=None, row_index: int):
        duty = ExamDuty.objects.create(
            cycle=self.cycle,
            session=self.session,
            course_code=f"EG{code}",
            exam_index=code,
            source_row_index=row_index,
        )
        return InvigilationAssignment.objects.create(
            cycle=self.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=staff_name,
            staff_profile=profile,
            match_status=InvigilationAssignment.MATCH_MATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )

    def test_ahmed_style_fixture_official_five(self):
        ahmed_user = User.objects.create_user(username="ahmed.ledger", password="testpass123")
        ahmed_profile = StaffProfile.objects.create(
            user=ahmed_user,
            name=AHMED_RAW,
            email="ahmed.ledger@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        for idx, code in enumerate(AHMED_CODES, start=1):
            self._create_assignment(code=code, staff_name=AHMED_RAW, profile=ahmed_profile, row_index=idx)

        supplemental = [
            SupplementalDutyEntry(
                raw_staff_name=AHMED_RAW,
                duty_code="SRD29",
                duty_type="SRD",
                source_section="SUPPORTING_REQUIREMENTS",
                source_page=12,
            ),
            SupplementalDutyEntry(
                raw_staff_name=AHMED_RAW,
                duty_code="S18",
                duty_type="STANDBY",
                source_section="STANDBY",
                source_page=11,
            ),
        ]
        persist_duty_ledger_for_extraction(
            cycle=self.cycle,
            extraction_run=self.extraction_run,
            supplemental_entries=supplemental,
        )

        summary = official_duty_summary_for_identity(
            self.cycle,
            invigilator_identity_key(AHMED_RAW),
        )
        self.assertEqual(summary.official_duty_count, 5)
        self.assertEqual(summary.linked_schedule_duty_count, 3)
        self.assertEqual(summary.other_duty_count, 2)
        self.assertEqual(set(summary.duty_codes), {"E46", "C37", "C43", "SRD29", "S18"})
        self.assertFalse(ExamDuty.objects.filter(cycle=self.cycle, exam_index__in=["S18", "SRD29"]).exists())

    def test_standby_counts_without_exam_duty(self):
        persist_duty_ledger_for_extraction(
            cycle=self.cycle,
            extraction_run=self.extraction_run,
            supplemental_entries=[
                SupplementalDutyEntry(
                    raw_staff_name="Staff Beta",
                    duty_code="S18",
                    duty_type="STANDBY",
                    source_section="STANDBY",
                )
            ],
        )
        entry = InvigilationDutyLedgerEntry.objects.get(duty_code="S18")
        self.assertEqual(entry.duty_type, InvigilationDutyLedgerEntry.DUTY_TYPE_STANDBY)
        self.assertIsNone(entry.linked_exam_duty_id)

    def test_srd_counts_without_exam_duty(self):
        persist_duty_ledger_for_extraction(
            cycle=self.cycle,
            extraction_run=self.extraction_run,
            supplemental_entries=[
                SupplementalDutyEntry(
                    raw_staff_name="Staff Gamma",
                    duty_code="SRD29",
                    duty_type="SRD",
                    source_section="SUPPORTING_REQUIREMENTS",
                )
            ],
        )
        entry = InvigilationDutyLedgerEntry.objects.get(duty_code="SRD29")
        self.assertEqual(entry.duty_type, InvigilationDutyLedgerEntry.DUTY_TYPE_SRD)

    def test_demo_alpha_chart_backed_remains_five(self):
        demo_alpha_user = User.objects.create_user(username="demo_alpha.ledger", password="testpass123")
        demo_alpha_profile = StaffProfile.objects.create(
            user=demo_alpha_user,
            name="Demo Staff Alpha",
            email="demo_alpha.ledger@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        chart = StaffDutyChartRow.objects.create(
            extraction_run=self.extraction_run,
            serial_number="60",
            staff_name_raw="Mr. Demo Staff Alpha",
            duty_count=5,
            staff_profile=demo_alpha_profile,
            match_status=InvigilationAssignment.MATCH_ALIAS_MATCHED,
        )
        classes = {
            "M26": CLASS_REGULAR_EXAM_INDEX,
            "S52": CLASS_STANDBY_DUTY,
            "E59": CLASS_REGULAR_EXAM_INDEX,
            "M112": CLASS_REGULAR_EXAM_INDEX,
            "C57": CLASS_REGULAR_EXAM_INDEX,
        }
        for idx, code in enumerate(DEMO_ALPHA_CODES):
            linked = None
            if code in {"M26", "E59"}:
                linked = ExamDuty.objects.create(
                    cycle=self.cycle,
                    session=self.session,
                    course_code=f"EG{code}",
                    exam_index=code,
                    source_row_index=50 + idx,
                )
                InvigilationAssignment.objects.create(
                    cycle=self.cycle,
                    exam_duty=linked,
                    role=InvigilationAssignment.ROLE_INVIGILATOR_1,
                    staff_name_raw="Mr. Demo Staff Alpha",
                    staff_profile=demo_alpha_profile,
                    status=InvigilationAssignment.STATUS_DRAFT,
                )
            StaffDutyChartCell.objects.create(
                chart_row=chart,
                column_index=idx,
                duty_code_raw=code,
                duty_code_normalized=code,
                code_classification=classes[code],
                linked_exam_duty=linked,
            )

        persist_duty_ledger_for_extraction(cycle=self.cycle, extraction_run=self.extraction_run)
        summary = official_duty_summary_for_identity(
            self.cycle,
            invigilator_identity_key("Mr. Demo Staff Alpha"),
        )
        self.assertEqual(summary.official_duty_count, 5)
        self.assertEqual(set(summary.duty_codes), set(DEMO_ALPHA_CODES))

    def test_same_staff_across_units_merges_under_one_identity(self):
        raw_mce = "Mr. Same Person"
        raw_eece = "Same Person"
        key = invigilator_identity_key(raw_mce)
        self.assertEqual(key, invigilator_identity_key(raw_eece))
        self._create_assignment(code="M10", staff_name=raw_mce, row_index=1)
        self._create_assignment(code="E20", staff_name=raw_eece, row_index=2)
        persist_duty_ledger_for_extraction(cycle=self.cycle, extraction_run=self.extraction_run)
        summary = official_duty_summary_for_identity(self.cycle, key)
        self.assertEqual(summary.official_duty_count, 2)
        self.assertEqual(set(summary.duty_codes), {"M10", "E20"})

    def test_saved_correction_propagates_staff_profile_to_ledger(self):
        user = User.objects.create_user(username="ledger.correct", password="testpass123")
        profile = StaffProfile.objects.create(
            user=user,
            name="Ledger Correct Staff",
            email="ledger.correct@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        raw = "Mr. Ledger Correct"
        self._create_assignment(code="M99", staff_name=raw, row_index=99)
        persist_duty_ledger_for_extraction(cycle=self.cycle, extraction_run=self.extraction_run)
        InvigilationStaffNameAlias.objects.create(
            raw_name=raw,
            normalized_name=invigilator_identity_key(raw),
            staff_profile=profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )
        InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name=raw,
            normalized_name=invigilator_identity_key(raw),
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
        )
        staff_alias_services.apply_saved_aliases_to_cycle(user=self.head, cycle=self.cycle)
        entry = InvigilationDutyLedgerEntry.objects.get(duty_code="M99")
        self.assertEqual(entry.staff_profile_id, profile.pk)

    def test_my_duties_after_publish_includes_standby_and_srd(self):
        user = User.objects.create_user(username="myduties.ledger", password="testpass123")
        profile = StaffProfile.objects.create(
            user=user,
            name=AHMED_RAW,
            email="myduties.ledger@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        self.cycle.status = InvigilationCycle.STATUS_PUBLISHED
        self.cycle.save(update_fields=["status", "updated_at"])
        for idx, code in enumerate(AHMED_CODES, start=1):
            duty = ExamDuty.objects.create(
                cycle=self.cycle,
                session=self.session,
                course_code=f"EG{code}",
                exam_index=code,
                source_row_index=idx,
            )
            InvigilationAssignment.objects.create(
                cycle=self.cycle,
                exam_duty=duty,
                role=InvigilationAssignment.ROLE_INVIGILATOR_1,
                staff_name_raw=AHMED_RAW,
                staff_profile=profile,
                status=InvigilationAssignment.STATUS_ACTIVE,
            )
        persist_duty_ledger_for_extraction(
            cycle=self.cycle,
            extraction_run=self.extraction_run,
            supplemental_entries=[
                SupplementalDutyEntry(
                    raw_staff_name=AHMED_RAW,
                    duty_code="SRD29",
                    duty_type="SRD",
                    source_section="SUPPORTING_REQUIREMENTS",
                ),
                SupplementalDutyEntry(
                    raw_staff_name=AHMED_RAW,
                    duty_code="S18",
                    duty_type="STANDBY",
                    source_section="STANDBY",
                ),
            ],
        )
        update_ledger_staff_profiles_for_identity(
            self.cycle,
            identity_key=invigilator_identity_key(AHMED_RAW),
            profile_id=profile.pk,
        )
        items = query_services.my_invigilation_duty_items(user, cycle=self.cycle)
        codes = {item.duty_code for item in items}
        self.assertEqual(codes, {"E46", "C37", "C43", "SRD29", "S18"})
        statuses = {item.duty_code: item.display_status for item in items}
        self.assertEqual(statuses["S18"], query_services.DISPLAY_STANDBY)
        self.assertEqual(statuses["SRD29"], query_services.DISPLAY_SRD)

    def test_diagnostic_command_runs(self):
        self._create_assignment(code="M1", staff_name="Diag Staff", row_index=1)
        persist_duty_ledger_for_extraction(cycle=self.cycle, extraction_run=self.extraction_run)
        out = StringIO()
        call_command("verify_invigilation_staff_duty_ledger", self.cycle.pk, stdout=out)
        self.assertIn("Total ledger entries", out.getvalue())

    def test_review_summary_uses_ledger(self):
        self._create_assignment(code="E46", staff_name=AHMED_RAW, row_index=46)
        persist_duty_ledger_for_extraction(
            cycle=self.cycle,
            extraction_run=self.extraction_run,
            supplemental_entries=[
                SupplementalDutyEntry(
                    raw_staff_name=AHMED_RAW,
                    duty_code="S18",
                    duty_type="STANDBY",
                    source_section="STANDBY",
                ),
            ],
        )
        summaries = build_duty_summaries_for_cycle(self.cycle)
        key = invigilator_identity_key(AHMED_RAW)
        self.assertEqual(summaries[key].official_duty_count, 2)

    def test_resolved_staff_rows_do_not_regain_manual_controls(self):
        raw = "Resolved Ledger Staff"
        profile_user = User.objects.create_user(username="resolved.ledger", password="testpass123")
        profile = StaffProfile.objects.create(
            user=profile_user,
            name="Resolved Ledger Staff Full",
            email="resolved.ledger@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        self._create_assignment(code="M55", staff_name=raw, profile=profile, row_index=55)
        persist_duty_ledger_for_extraction(cycle=self.cycle, extraction_run=self.extraction_run)
        InvigilationStaffNameAlias.objects.create(
            raw_name=raw,
            normalized_name=invigilator_identity_key(raw),
            staff_profile=profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )
        record = InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name=raw,
            normalized_name=invigilator_identity_key(raw),
            staff_profile=profile,
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            auto_match_status=InvigilationAssignment.MATCH_ALIAS_MATCHED,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
            remarks=staff_alias_services.SAVED_CORRECTION_RESOLVED_REMARK,
        )
        result = staff_matching_review_services.build_staff_matching_review(self.cycle)
        row = next(r for r in result.normal_rows if r.raw_name == raw)
        self.assertFalse(row.requires_manual_review)
        self.assertIn("saved staff-name correction", row.review_display_label.casefold())

    def test_annexure_still_skipped_by_supplemental_parser(self):
        from apps.exams_invigilation.parser.annexure_guard import page_should_stop_parsing
        from apps.exams_invigilation.parser.supplemental_duty_parser import (
            extract_page_aware_table_rows,
            parse_supplemental_duties_from_page_rows,
        )

        rows = [
            (1, ["Standby invigilation", "", ""]),
            (1, ["Date", "Session time", "Standby index", "Name of the Invigilator"]),
            (1, ["Day 1", "09:00", "S9", "Annexure Staff"]),
            (2, ["Annexure I", "Invigilation Duty SWAP Form"]),
            (2, ["REQUESTER INVIGILATION DUTY DETAILS", "", ""]),
        ]
        self.assertTrue(page_should_stop_parsing("Annexure I\nInvigilation Duty SWAP Form"))
        result = parse_supplemental_duties_from_page_rows(rows)
        codes = {entry.duty_code for entry in result.entries}
        self.assertIn("S9", codes)
        self.assertEqual(len([c for c in codes if c.startswith("ANN")]), 0)


class LedgerProfileBackfillTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_ledger_backfill_head")
        cls.role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.cycle = InvigilationCycle.objects.create(
            title="Ledger backfill cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.head,
            status=InvigilationCycle.STATUS_EXTRACTED,
        )
        cls.extraction_run = PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
        )

    def _ledger_entry(self, *, code: str, raw_name: str, duty_type: str, source: str):
        return InvigilationDutyLedgerEntry.objects.create(
            cycle=self.cycle,
            extraction_run=self.extraction_run,
            raw_staff_name=raw_name,
            normalized_identity_key=invigilator_identity_key(raw_name),
            duty_code=code,
            duty_type=duty_type,
            source_section=source,
            counts_toward_official_total=True,
        )

    def test_backfill_from_match_row(self):
        user = User.objects.create_user(username="match.backfill", password="testpass123")
        profile = StaffProfile.objects.create(
            user=user,
            name="Match Backfill Staff",
            email="match.backfill@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        raw = "Mr. Match Backfill"
        InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name=raw,
            normalized_name=invigilator_identity_key(raw),
            staff_profile=profile,
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            auto_match_status=InvigilationAssignment.MATCH_ALIAS_MATCHED,
        )
        entry = self._ledger_entry(code="S18", raw_name=raw, duty_type="STANDBY", source="STANDBY")
        from apps.exams_invigilation.services.ledger_profile_backfill_services import (
            backfill_ledger_staff_profiles_for_cycle,
        )

        result = backfill_ledger_staff_profiles_for_cycle(self.cycle)
        entry.refresh_from_db()
        self.assertEqual(result.updated, 1)
        self.assertEqual(entry.staff_profile_id, profile.pk)

    def test_backfill_from_assignment_row(self):
        user = User.objects.create_user(username="assign.backfill", password="testpass123")
        profile = StaffProfile.objects.create(
            user=user,
            name="Assign Backfill Staff",
            email="assign.backfill@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        raw = "Assign Backfill Person"
        session = ExamSession.objects.create(
            cycle=self.cycle,
            exam_day="Mon",
            exam_date=date(2026, 6, 1),
            start_time=time(9, 0),
            sort_key="2026-06-01T09:00",
        )
        duty = ExamDuty.objects.create(cycle=self.cycle, session=session, exam_index="M11", source_row_index=1)
        InvigilationAssignment.objects.create(
            cycle=self.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=raw,
            staff_profile=profile,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        entry = self._ledger_entry(code="SRD29", raw_name=raw, duty_type="SRD", source="SUPPORTING_REQUIREMENTS")
        from apps.exams_invigilation.services.ledger_profile_backfill_services import (
            backfill_ledger_staff_profiles_for_cycle,
        )

        backfill_ledger_staff_profiles_for_cycle(self.cycle)
        entry.refresh_from_db()
        self.assertEqual(entry.staff_profile_id, profile.pk)

    def test_backfill_from_chart_row(self):
        user = User.objects.create_user(username="chart.backfill", password="testpass123")
        profile = StaffProfile.objects.create(
            user=user,
            name="Chart Backfill Staff",
            email="chart.backfill@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        raw = "Mr. Chart Backfill"
        StaffDutyChartRow.objects.create(
            extraction_run=self.extraction_run,
            serial_number="1",
            staff_name_raw=raw,
            staff_profile=profile,
            duty_count=1,
        )
        entry = self._ledger_entry(code="S52", raw_name=raw, duty_type="STANDBY", source="STANDBY")
        from apps.exams_invigilation.services.ledger_profile_backfill_services import (
            backfill_ledger_staff_profiles_for_cycle,
        )

        backfill_ledger_staff_profiles_for_cycle(self.cycle)
        entry.refresh_from_db()
        self.assertEqual(entry.staff_profile_id, profile.pk)

    def test_backfill_from_saved_correction(self):
        user = User.objects.create_user(username="alias.backfill", password="testpass123")
        profile = StaffProfile.objects.create(
            user=user,
            name="Alias Backfill Staff",
            email="alias.backfill@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        raw = "Mr. Alias Backfill"
        InvigilationStaffNameAlias.objects.create(
            raw_name=raw,
            normalized_name=invigilator_identity_key(raw),
            staff_profile=profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )
        entry = self._ledger_entry(code="S18", raw_name=raw, duty_type="STANDBY", source="STANDBY")
        from apps.exams_invigilation.services.ledger_profile_backfill_services import (
            backfill_ledger_staff_profiles_for_cycle,
        )

        backfill_ledger_staff_profiles_for_cycle(self.cycle)
        entry.refresh_from_db()
        self.assertEqual(entry.staff_profile_id, profile.pk)

    def test_unsafe_fuzzy_match_does_not_auto_link(self):
        user = User.objects.create_user(username="fuzzy.other", password="testpass123")
        StaffProfile.objects.create(
            user=user,
            name="Completely Different Person",
            email="fuzzy.other@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        raw = "Mr. Unmatched Ledger Only"
        entry = self._ledger_entry(code="S77", raw_name=raw, duty_type="STANDBY", source="STANDBY")
        from apps.exams_invigilation.services.ledger_profile_backfill_services import (
            backfill_ledger_staff_profiles_for_cycle,
        )

        backfill_ledger_staff_profiles_for_cycle(self.cycle)
        entry.refresh_from_db()
        self.assertIsNone(entry.staff_profile_id)

    def test_ahmed_srd_and_standby_link_to_profile(self):
        user = User.objects.create_user(username="ahmed.backfill", password="testpass123")
        profile = StaffProfile.objects.create(
            user=user,
            name=AHMED_RAW,
            email="ahmed.backfill@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        session = ExamSession.objects.create(
            cycle=self.cycle,
            exam_day="Tue",
            exam_date=date(2026, 6, 2),
            start_time=time(10, 0),
            sort_key="2026-06-02T10:00",
        )
        for idx, code in enumerate(AHMED_CODES, start=1):
            duty = ExamDuty.objects.create(
                cycle=self.cycle,
                session=session,
                exam_index=code,
                source_row_index=idx,
            )
            InvigilationAssignment.objects.create(
                cycle=self.cycle,
                exam_duty=duty,
                role=InvigilationAssignment.ROLE_INVIGILATOR_1,
                staff_name_raw=AHMED_RAW,
                staff_profile=profile,
                status=InvigilationAssignment.STATUS_DRAFT,
            )
        for code, duty_type, source in [
            ("SRD29", "SRD", "SUPPORTING_REQUIREMENTS"),
            ("S18", "STANDBY", "STANDBY"),
        ]:
            self._ledger_entry(code=code, raw_name=AHMED_RAW, duty_type=duty_type, source=source)
        from apps.exams_invigilation.services.ledger_profile_backfill_services import (
            backfill_ledger_staff_profiles_for_cycle,
        )

        backfill_ledger_staff_profiles_for_cycle(self.cycle)
        supplemental = InvigilationDutyLedgerEntry.objects.filter(
            extraction_run=self.extraction_run,
            normalized_identity_key=invigilator_identity_key(AHMED_RAW),
            duty_code__in=["SRD29", "S18"],
        )
        self.assertEqual(supplemental.count(), 2)
        self.assertTrue(all(entry.staff_profile_id == profile.pk for entry in supplemental))

    def test_unresolved_count_blocks_ready_to_confirm(self):
        user = User.objects.create_user(username="ready.block", password="testpass123")
        profile = StaffProfile.objects.create(
            user=user,
            name="Ready Block Staff",
            email="ready.block@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        raw = "Ready Block Person"
        session = ExamSession.objects.create(
            cycle=self.cycle,
            exam_day="Wed",
            exam_date=date(2026, 6, 3),
            start_time=time(11, 0),
            sort_key="2026-06-03T11:00",
        )
        duty = ExamDuty.objects.create(cycle=self.cycle, session=session, exam_index="M77", source_row_index=1)
        InvigilationAssignment.objects.create(
            cycle=self.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=raw,
            staff_profile=profile,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        blocked = self._ledger_entry(code="S18", raw_name=raw, duty_type="STANDBY", source="STANDBY")
        orphan = self._ledger_entry(
            code="S99",
            raw_name="Orphan Ledger Only Name",
            duty_type="STANDBY",
            source="STANDBY",
        )
        from apps.exams_invigilation.services import staff_matching_review_services

        readiness_before = staff_matching_review_services.compute_publish_readiness(self.cycle)
        blocked.refresh_from_db()
        orphan.refresh_from_db()
        self.assertEqual(blocked.staff_profile_id, profile.pk)
        self.assertIsNone(orphan.staff_profile_id)
        self.assertGreater(readiness_before.parsed_duties_needing_profile_count, 0)
        self.assertEqual(readiness_before.operational_readiness_label, "Needs duty profile review")

    def test_fragment_unresolved_does_not_block_ready(self):
        from apps.exams_invigilation.services.ledger_profile_backfill_services import (
            counting_unresolved_ledger_entries_needing_review,
        )

        self._ledger_entry(
            code="S1",
            raw_name="DemoFragment",
            duty_type="STANDBY",
            source="STANDBY",
        )
        InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name="DemoFragment",
            normalized_name=invigilator_identity_key("DemoFragment"),
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
            remarks="FRAGMENT_QUARANTINED",
        )
        self.assertEqual(counting_unresolved_ledger_entries_needing_review(self.cycle), 0)


class SupplementalOnlyIdentityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_supplemental_head")
        cls.role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.cycle = InvigilationCycle.objects.create(
            title="Supplemental-only identity cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.head,
            status=InvigilationCycle.STATUS_EXTRACTED,
        )
        cls.extraction_run = PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
        )

    def _supplemental_entry(self, *, code: str, raw_name: str, duty_type: str, source: str):
        return InvigilationDutyLedgerEntry.objects.create(
            cycle=self.cycle,
            extraction_run=self.extraction_run,
            raw_staff_name=raw_name,
            normalized_identity_key=invigilator_identity_key(raw_name),
            duty_code=code,
            duty_type=duty_type,
            source_section=source,
            source_page=22,
            counts_toward_official_total=True,
        )

    def test_supplemental_only_identity_appears_in_staff_matching_review(self):
        raw = "Mrs. Supplemental Only Person"
        self._supplemental_entry(code="S60", raw_name=raw, duty_type="STANDBY", source="STANDBY")
        self._supplemental_entry(code="SRD33", raw_name=raw, duty_type="SRD", source="SUPPORTING_REQUIREMENTS")

        from apps.exams_invigilation.services import staff_matching_review_services

        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        result = staff_matching_review_services.build_staff_matching_review(self.cycle)
        row = next((r for r in result.normal_rows if r.raw_name == raw), None)
        self.assertIsNotNone(row)
        self.assertTrue(row.requires_manual_review)
        self.assertIn("STANDBY", row.sources)
        self.assertIn("SRD", row.sources)
        self.assertEqual(row.official_duty_count, 2)
        self.assertEqual(set(row.duty_codes), {"S60", "SRD33"})

    def test_confirming_review_row_updates_ledger_staff_profile(self):
        user = User.objects.create_user(username="confirm.supplemental", password="testpass123")
        profile = StaffProfile.objects.create(
            user=user,
            name="Confirm Supplemental Staff",
            email="confirm.supplemental@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        raw = "Mrs. Confirm Supplemental"
        self._supplemental_entry(code="S61", raw_name=raw, duty_type="STANDBY", source="STANDBY")
        from apps.exams_invigilation.services import staff_matching_review_services

        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        key = invigilator_identity_key(raw)
        ok, _message = staff_matching_review_services.confirm_staff_name_match(
            user=self.head,
            cycle=self.cycle,
            normalized_name=key,
            staff_profile_id=profile.pk,
            save_for_future=True,
        )
        self.assertTrue(ok)
        entry = InvigilationDutyLedgerEntry.objects.get(duty_code="S61")
        self.assertEqual(entry.staff_profile_id, profile.pk)

    def test_exact_saved_correction_auto_links_supplemental_only_entry(self):
        user = User.objects.create_user(username="alias.supplemental", password="testpass123")
        profile = StaffProfile.objects.create(
            user=user,
            name="Alias Supplemental Staff",
            email="alias.supplemental@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        raw = "Mrs. Alias Supplemental"
        InvigilationStaffNameAlias.objects.create(
            raw_name=raw,
            normalized_name=invigilator_identity_key(raw),
            staff_profile=profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )
        self._supplemental_entry(code="SRD40", raw_name=raw, duty_type="SRD", source="SUPPORTING_REQUIREMENTS")
        from apps.exams_invigilation.services.ledger_profile_backfill_services import (
            backfill_ledger_staff_profiles_for_cycle,
        )

        backfill_ledger_staff_profiles_for_cycle(self.cycle)
        entry = InvigilationDutyLedgerEntry.objects.get(duty_code="SRD40")
        self.assertEqual(entry.staff_profile_id, profile.pk)

    def test_resolved_supplemental_unblocks_readiness(self):
        user = User.objects.create_user(username="resolve.supplemental", password="testpass123")
        profile = StaffProfile.objects.create(
            user=user,
            name="Resolve Supplemental Staff",
            email="resolve.supplemental@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        raw = "Mrs. Resolve Supplemental"
        self._supplemental_entry(code="S62", raw_name=raw, duty_type="STANDBY", source="STANDBY")
        from apps.exams_invigilation.services import staff_matching_review_services

        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        blocked = staff_matching_review_services.compute_publish_readiness(self.cycle)
        self.assertEqual(blocked.operational_readiness_label, "Needs duty profile review")

        staff_matching_review_services.confirm_staff_name_match(
            user=self.head,
            cycle=self.cycle,
            normalized_name=invigilator_identity_key(raw),
            staff_profile_id=profile.pk,
        )
        ready = staff_matching_review_services.compute_publish_readiness(self.cycle)
        self.assertEqual(ready.parsed_duties_needing_profile_count, 0)
        self.assertEqual(ready.operational_readiness_label, "Ready to confirm extraction")

    def test_build_supplemental_only_unresolved_table(self):
        raw = "Mrs. Table Supplemental"
        self._supplemental_entry(code="S63", raw_name=raw, duty_type="STANDBY", source="STANDBY")
        from apps.exams_invigilation.services.ledger_profile_backfill_services import (
            build_supplemental_only_unresolved_table,
        )

        rows = build_supplemental_only_unresolved_table(self.cycle)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].raw_staff_name, raw)
        self.assertEqual(rows[0].duty_codes, ["S63"])
        self.assertIn("STANDBY", rows[0].duty_types)


class SupplementalSlashSplitTests(TestCase):
    def test_slash_separated_standby_cell_creates_two_entries(self):
        from apps.exams_invigilation.parser.supplemental_duty_parser import (
            parse_supplemental_duties_from_page_rows,
        )

        page_rows = [
            (23, ["Standby Invigilation Duties"]),
            (23, ["Date", "Session", "Index", "Name of the Invigilator"]),
            (
                23,
                ["", "", "S92", "Dr. Demo Supplemental Theta / Dr. Demo Supplemental Iota"],
            ),
        ]
        result = parse_supplemental_duties_from_page_rows(page_rows)
        s92 = [entry for entry in result.entries if entry.duty_code == "S92"]
        self.assertEqual(len(s92), 2)
        names = {entry.raw_staff_name for entry in s92}
        self.assertEqual(
            names,
            {"Dr. Demo Supplemental Theta", "Dr. Demo Supplemental Iota"},
        )
        self.assertTrue(all(entry.source_raw_cell for entry in s92))

    def test_slash_split_persisted_as_separate_ledger_rows(self):
        from apps.exams_invigilation.parser.supplemental_duty_parser import SupplementalDutyEntry
        from apps.exams_invigilation.services.ledger_persistence_services import (
            persist_duty_ledger_for_extraction,
        )

        head = _create_ac_head_user("slash_split_head")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cycle = InvigilationCycle.objects.create(
            title="Slash split cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=head,
            status=InvigilationCycle.STATUS_EXTRACTED,
        )
        extraction_run = PdfExtractionRun.objects.create(
            cycle=cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
        )
        supplemental = [
            SupplementalDutyEntry(
                raw_staff_name="Dr. Demo Supplemental Theta",
                duty_code="S92",
                duty_type="STANDBY",
                source_section="STANDBY",
                source_page=23,
                source_raw_cell="Dr. Demo Supplemental Theta / Dr. Demo Supplemental Iota",
            ),
            SupplementalDutyEntry(
                raw_staff_name="Dr. Demo Supplemental Iota",
                duty_code="S92",
                duty_type="STANDBY",
                source_section="STANDBY",
                source_page=23,
                source_raw_cell="Dr. Demo Supplemental Theta / Dr. Demo Supplemental Iota",
            ),
        ]
        persist_duty_ledger_for_extraction(
            cycle=cycle,
            extraction_run=extraction_run,
            supplemental_entries=supplemental,
        )
        entries = InvigilationDutyLedgerEntry.objects.filter(
            extraction_run=extraction_run,
            duty_code="S92",
        )
        self.assertEqual(entries.count(), 2)
        self.assertTrue(all(entry.counts_toward_official_total for entry in entries))


class VerifiedSupplementalMappingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("verified_supplemental_head")
        cls.role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.cycle = InvigilationCycle.objects.create(
            title="Verified supplemental mapping cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.head,
            status=InvigilationCycle.STATUS_EXTRACTED,
        )
        cls.extraction_run = PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
        )
        cls.profile = StaffProfile.objects.create(
            user=User.objects.create_user(username="verified.supplemental", password="testpass123"),
            name="Dr. Demo Supplemental Alpha",
            email="demo.supplemental.01@example.com",
            role=cls.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )

    def test_verified_mapping_resolves_ledger_and_creates_saved_correction(self):
        raw = "Dr. Demo Supplemental Alpha"
        InvigilationDutyLedgerEntry.objects.create(
            cycle=self.cycle,
            extraction_run=self.extraction_run,
            raw_staff_name=raw,
            normalized_identity_key=invigilator_identity_key(raw),
            duty_code="S17",
            duty_type="STANDBY",
            source_section="STANDBY",
            source_page=22,
            counts_toward_official_total=True,
        )
        from apps.exams_invigilation.services.supplemental_staff_resolution_services import (
            VerifiedSupplementalMapping,
            apply_verified_supplemental_mapping,
        )

        row = apply_verified_supplemental_mapping(
            cycle=self.cycle,
            mapping=VerifiedSupplementalMapping(
                raw_name=raw,
                email="demo.supplemental.01@example.com",
                display_name="Dr. Demo Supplemental Alpha",
                duty_codes=["S17"],
            ),
            actor=self.head,
            dry_run=False,
        )
        entry = InvigilationDutyLedgerEntry.objects.get(duty_code="S17")
        self.assertEqual(entry.staff_profile_id, self.profile.pk)
        self.assertIsNotNone(row.alias_id)
        alias = InvigilationStaffNameAlias.objects.get(pk=row.alias_id)
        self.assertEqual(alias.staff_profile_id, self.profile.pk)

    def test_readiness_ready_after_all_supplemental_resolved(self):
        raw = "Mrs. Resolve All Supplemental"
        user = User.objects.create_user(username="resolve.all.supplemental", password="testpass123")
        profile = StaffProfile.objects.create(
            user=user,
            name="Resolve All Supplemental",
            email="resolve.all.supplemental@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        InvigilationDutyLedgerEntry.objects.create(
            cycle=self.cycle,
            extraction_run=self.extraction_run,
            raw_staff_name=raw,
            normalized_identity_key=invigilator_identity_key(raw),
            duty_code="S64",
            duty_type="STANDBY",
            source_section="STANDBY",
            counts_toward_official_total=True,
        )
        from apps.exams_invigilation.services import staff_matching_review_services
        from apps.exams_invigilation.services.supplemental_staff_resolution_services import (
            VerifiedSupplementalMapping,
            apply_verified_supplemental_mapping,
        )

        apply_verified_supplemental_mapping(
            cycle=self.cycle,
            mapping=VerifiedSupplementalMapping(
                raw_name=raw,
                email=profile.email,
                display_name=profile.name,
                duty_codes=["S64"],
            ),
            actor=self.head,
            dry_run=False,
        )
        readiness = staff_matching_review_services.compute_publish_readiness(self.cycle)
        self.assertEqual(readiness.parsed_duties_needing_profile_count, 0)
        self.assertEqual(readiness.operational_readiness_label, "Ready to confirm extraction")
