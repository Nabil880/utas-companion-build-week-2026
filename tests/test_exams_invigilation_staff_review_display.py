"""INVIG-1Y: staff matching review duty counts and resolved-row display."""

from __future__ import annotations

from datetime import date, time
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.exams_invigilation.models import (
    ExamDuty,
    ExamSession,
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationStaffNameAlias,
    InvigilationStaffNameMatch,
    PdfExtractionRun,
    StaffDutyChartCell,
    StaffDutyChartRow,
)
from apps.exams_invigilation.parser.duty_code_classifier import (
    CLASS_REGULAR_EXAM_INDEX,
    CLASS_STANDBY_DUTY,
)
from apps.exams_invigilation.services import (
    query_services,
    staff_alias_services,
    staff_matching_review_services,
)
from apps.exams_invigilation.services.staff_duty_review_summary import build_duty_summaries_for_cycle
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key
from tests.test_exams_invigilation_permissions import SHARED_BRANCH, SHARED_UNIT, _create_ac_head_user

User = get_user_model()

DEMO_BETA_CODES = ["M21", "S79", "E60", "M96", "M119"]
DEMO_ALPHA_CODES = ["M26", "S52", "E59", "M112", "C57"]


class StaffReviewDutySummaryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_review_duty_head")
        cls.role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.demo_beta_user = User.objects.create_user(
            username="demo_beta.review",
            email="demo_beta.review@example.com",
            password="testpass123",
        )
        cls.demo_beta_profile = StaffProfile.objects.create(
            user=cls.demo_beta_user,
            name="Demo Staff Beta",
            email="demo_beta.review@example.com",
            role=cls.role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.demo_alpha_user = User.objects.create_user(
            username="demo_alpha.review",
            email="demo_alpha.review@example.com",
            password="testpass123",
        )
        cls.demo_alpha_profile = StaffProfile.objects.create(
            user=cls.demo_alpha_user,
            name="Demo Staff Alpha",
            email="demo_alpha.review@example.com",
            role=cls.role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.cycle = InvigilationCycle.objects.create(
            title="Staff review duty test cycle",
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
        session = ExamSession.objects.create(
            cycle=cls.cycle,
            exam_day="Monday",
            exam_date=date(2026, 6, 1),
            start_time=time(9, 0),
            sort_key="2026-06-01T09:00",
        )

        demo_beta_chart = StaffDutyChartRow.objects.create(
            extraction_run=cls.extraction_run,
            serial_number="10",
            staff_name_raw="Ms. Demo Staff Beta",
            mobile_number="90000104",
            duty_count=5,
            staff_profile=cls.demo_beta_profile,
            match_status=InvigilationAssignment.MATCH_ALIAS_MATCHED,
            source_page=1,
        )
        demo_beta_class = {
            "M21": CLASS_REGULAR_EXAM_INDEX,
            "S79": CLASS_STANDBY_DUTY,
            "E60": CLASS_REGULAR_EXAM_INDEX,
            "M96": CLASS_REGULAR_EXAM_INDEX,
            "M119": CLASS_REGULAR_EXAM_INDEX,
        }
        for idx, code in enumerate(DEMO_BETA_CODES):
            linked = None
            if code in {"M21", "E60", "M96"}:
                linked = ExamDuty.objects.create(
                    cycle=cls.cycle,
                    session=session,
                    course_code=f"EG{code}",
                    exam_index=code,
                    source_row_index=idx + 1,
                )
                InvigilationAssignment.objects.create(
                    cycle=cls.cycle,
                    exam_duty=linked,
                    role=InvigilationAssignment.ROLE_INVIGILATOR_1,
                    staff_name_raw="Ms. Demo Staff Beta",
                    staff_profile=cls.demo_beta_profile,
                    match_status=InvigilationAssignment.MATCH_ALIAS_MATCHED,
                    status=InvigilationAssignment.STATUS_DRAFT,
                )
            StaffDutyChartCell.objects.create(
                chart_row=demo_beta_chart,
                column_index=idx,
                duty_code_raw=code,
                duty_code_normalized=code,
                code_classification=demo_beta_class[code],
                linked_exam_duty=linked,
            )

        demo_alpha_chart = StaffDutyChartRow.objects.create(
            extraction_run=cls.extraction_run,
            serial_number="11",
            staff_name_raw="Mr. Demo Staff Alpha",
            mobile_number="90000105",
            duty_count=5,
            staff_profile=cls.demo_alpha_profile,
            match_status=InvigilationAssignment.MATCH_ALIAS_MATCHED,
            source_page=2,
        )
        demo_alpha_class = {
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
                    cycle=cls.cycle,
                    session=session,
                    course_code=f"EG{code}2",
                    exam_index=code,
                    source_row_index=20 + idx,
                )
                InvigilationAssignment.objects.create(
                    cycle=cls.cycle,
                    exam_duty=linked,
                    role=InvigilationAssignment.ROLE_INVIGILATOR_1,
                    staff_name_raw="Mr. Demo Staff Alpha",
                    staff_profile=cls.demo_alpha_profile,
                    match_status=InvigilationAssignment.MATCH_ALIAS_MATCHED,
                    status=InvigilationAssignment.STATUS_DRAFT,
                )
            StaffDutyChartCell.objects.create(
                chart_row=demo_alpha_chart,
                column_index=idx,
                duty_code_raw=code,
                duty_code_normalized=code,
                code_classification=demo_alpha_class[code],
                linked_exam_duty=linked,
            )

        InvigilationStaffNameAlias.objects.create(
            raw_name="Ms. Demo Staff Beta",
            normalized_name=invigilator_identity_key("Ms. Demo Staff Beta"),
            staff_profile=cls.demo_beta_profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )
        InvigilationStaffNameAlias.objects.create(
            raw_name="Mr. Demo Staff Alpha",
            normalized_name=invigilator_identity_key("Mr. Demo Staff Alpha"),
            staff_profile=cls.demo_alpha_profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )

        fragment_duty = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGSIY",
            exam_index="M99",
            source_row_index=99,
        )
        InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=fragment_duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw="DemoFragment",
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_CANCELLED,
        )

        schedule_only_duty = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGSO",
            exam_index="M88",
            source_row_index=88,
        )
        InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=schedule_only_duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw="Dr. Schedule Only Person",
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )

    def _run_flow(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        staff_alias_services.apply_saved_aliases_to_cycle(
            user=self.head,
            cycle=self.cycle,
            auto_apply=True,
        )

    def test_chart_backed_official_duty_count_from_chart_row(self):
        self._run_flow()
        summaries = build_duty_summaries_for_cycle(self.cycle)
        demo_beta_key = invigilator_identity_key("Ms. Demo Staff Beta")
        summary = summaries[demo_beta_key]
        self.assertTrue(summary.is_chart_backed)
        self.assertEqual(summary.official_duty_count, 5)
        self.assertEqual(summary.duty_codes, DEMO_BETA_CODES)
        self.assertIn("S79", summary.duty_codes)

    def test_standby_counts_toward_official_without_exam_duty(self):
        self._run_flow()
        summaries = build_duty_summaries_for_cycle(self.cycle)
        demo_alpha_key = invigilator_identity_key("Mr. Demo Staff Alpha")
        summary = summaries[demo_alpha_key]
        self.assertEqual(summary.official_duty_count, 5)
        self.assertIn("S52", summary.duty_codes)
        self.assertGreater(summary.chart_only_standby_count, 0)
        self.assertFalse(ExamDuty.objects.filter(cycle=self.cycle, exam_index="S52").exists())

    def test_schedule_only_falls_back_to_assignment_count(self):
        self._run_flow()
        key = invigilator_identity_key("Dr. Schedule Only Person")
        summary = build_duty_summaries_for_cycle(self.cycle)[key]
        self.assertFalse(summary.is_chart_backed)
        self.assertEqual(summary.official_duty_count, 1)
        self.assertEqual(summary.linked_schedule_duty_count, 1)

    def test_saved_correction_row_not_displayed_as_pending(self):
        self._run_flow()
        result = staff_matching_review_services.build_staff_matching_review(self.cycle)
        demo_beta = next(
            row for row in result.normal_rows
            if "Staff Beta" in row.raw_name
        )
        self.assertFalse(demo_beta.requires_manual_review)
        self.assertEqual(
            demo_beta.review_display_label,
            staff_alias_services.SAVED_CORRECTION_RESOLVED_LABEL,
        )
        self.assertNotEqual(demo_beta.review_display_label, "PENDING")
        self.assertNotEqual(demo_beta.review_display_label, "Needs review")

    def test_demo_beta_shows_official_five_not_three(self):
        self._run_flow()
        result = staff_matching_review_services.build_staff_matching_review(self.cycle)
        demo_beta = next(row for row in result.normal_rows if "Staff Beta" in row.raw_name)
        self.assertEqual(demo_beta.official_duty_count, 5)
        self.assertEqual(demo_beta.assignment_count, 3)
        self.assertEqual(demo_beta.duty_codes, DEMO_BETA_CODES)

    def test_demo_alpha_shows_official_five(self):
        self._run_flow()
        result = staff_matching_review_services.build_staff_matching_review(self.cycle)
        demo_alpha = next(row for row in result.normal_rows if "Staff Alpha" in row.raw_name)
        self.assertEqual(demo_alpha.official_duty_count, 5)
        self.assertEqual(demo_alpha.duty_codes, DEMO_ALPHA_CODES)

    def test_fragment_excluded_from_normal_review_list(self):
        self._run_flow()
        result = staff_matching_review_services.build_staff_matching_review(self.cycle)
        normal_raw = {row.raw_name for row in result.normal_rows}
        self.assertNotIn("DemoFragment", normal_raw)
        self.assertEqual(len(result.suppressed_fragment_rows), 1)
        self.assertEqual(result.suppressed_fragment_rows[0].raw_name, "DemoFragment")

    def test_review_page_hides_manual_controls_for_resolved_rows(self):
        self._run_flow()
        client = Client()
        client.force_login(self.head)
        resp = client.get(reverse("exams_invigilation:staff_matching_review", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertIn("Official duties", content)
        self.assertIn(staff_alias_services.SAVED_CORRECTION_RESOLVED_LABEL, content)
        self.assertIn("Suppressed parser fragments", content)
        self.assertIn("DemoFragment", content)
        demo_beta_idx = content.find("Demo Staff Beta")
        self.assertGreater(demo_beta_idx, -1)
        demo_beta_slice = content[demo_beta_idx : demo_beta_idx + 2500]
        self.assertNotIn("Choose profile", demo_beta_slice)
        self.assertNotIn("Confirm match", demo_beta_slice)

    def test_verify_staff_review_counts_command(self):
        self._run_flow()
        out = StringIO()
        call_command("verify_invigilation_staff_review_counts", self.cycle.pk, stdout=out)
        output = out.getvalue()
        self.assertIn("PASS: no display-invalid resolved rows", output)
        self.assertIn("Suppressed fragments: 1", output)

    def test_my_duties_published_fixture_uses_chart_official_count(self):
        self.cycle.status = InvigilationCycle.STATUS_PUBLISHED
        self.cycle.extraction_confirmed_at = timezone.now()
        self.cycle.save(update_fields=["status", "extraction_confirmed_at"])
        for assignment in InvigilationAssignment.objects.filter(cycle=self.cycle, staff_profile=self.demo_alpha_profile):
            assignment.status = InvigilationAssignment.STATUS_ACTIVE
            assignment.save(update_fields=["status"])
        self.assertEqual(
            query_services.my_invigilation_chart_duty_count(self.demo_alpha_user, cycle=self.cycle),
            5,
        )
