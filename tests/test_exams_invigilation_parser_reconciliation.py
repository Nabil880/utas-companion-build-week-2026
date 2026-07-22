from __future__ import annotations

from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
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
    official_chart_duty_codes_from_cells,
)
from apps.exams_invigilation.parser.reconciliation import reconcile_schedule_with_chart
from apps.exams_invigilation.parser.row_processor import process_schedule_rows
from apps.exams_invigilation.parser.staff_duty_chart_parser import ChartDutyCell, ChartStaffRow, StaffDutyChartParseResult
from apps.exams_invigilation.parser.staff_name_fragment_guard import (
    ACTION_CLEAN,
    ACTION_QUARANTINE,
    assess_invigilator_raw_name,
    is_single_token_raw_name,
)
from apps.exams_invigilation.parser import NormalizedScheduleRow
from apps.exams_invigilation.services import query_services
from apps.exams_invigilation.services.staff_duty_reconciliation import (
    STATUS_OK,
    build_staff_duty_reconciliation_report,
    resolve_demo_gamma_canonical_profile,
    run_staff_duty_reconciliation,
)
from apps.exams_invigilation.services.staff_matching import match_staff_name, normalize_invigilator_name
from apps.workflows.models import AuditLog
from tests.test_exams_invigilation_permissions import SHARED_BRANCH, SHARED_UNIT, _create_ac_head_user

User = get_user_model()

DEMO_ALPHA_CODES = ["M26", "S52", "E59", "M112", "C57"]


def _chart_cell(code: str, *, classification: str = CLASS_REGULAR_EXAM_INDEX) -> ChartDutyCell:
    return ChartDutyCell(
        column_index=0,
        date_label="31-May",
        session_label="9.00-11.00",
        duty_code_raw=code,
        duty_code_normalized=code,
        code_classification=classification,
    )


def _demo_alpha_chart_row(*, duty_count: int = 5) -> ChartStaffRow:
    cells = [
        _chart_cell("M26"),
        _chart_cell("S52", classification=CLASS_STANDBY_DUTY),
        _chart_cell("E59"),
        _chart_cell("M112"),
        _chart_cell("C57"),
    ]
    return ChartStaffRow(
        serial_number="42",
        staff_name_raw="Mr. Demo Staff Alpha",
        mobile_number="90000105",
        remarks="",
        duty_count=duty_count,
        source_page=32,
        cells=cells,
    )


class FragmentGuardTests(TestCase):
    def test_demo_fragment_quarantined_as_single_token_fragment(self):
        self.assertTrue(is_single_token_raw_name("DemoFragment"))
        assessment = assess_invigilator_raw_name("DemoFragment")
        self.assertEqual(assessment.action, ACTION_QUARANTINE)

    def test_didi_prefix_cleaned_not_quarantined(self):
        raw = "didi Mr. Demo Staff Epsilon"
        assessment = assess_invigilator_raw_name(raw)
        self.assertEqual(assessment.action, ACTION_CLEAN)
        self.assertEqual(assessment.raw_name, raw)
        self.assertIn("Mr.", assessment.effective_name)
        self.assertIn("Epsilon", assessment.effective_name)

    def test_mohammed_moosa_remains_matchable_after_cleaning(self):
        raw = "didi Mr. Demo Staff Epsilon"
        assessment = assess_invigilator_raw_name(raw)
        clean_match = match_staff_name(assessment.effective_name)
        direct_match = match_staff_name("Mr. Demo Staff Epsilon")
        self.assertEqual(clean_match.status, direct_match.status)

    def test_parser_skips_quarantined_assignment_for_demo_fragment(self):
        row = NormalizedScheduleRow(
            row_index=1,
            exam_day="Sunday",
            exam_date="31-May-26",
            time="9.00-11.00",
            course_code="EGCO3100",
            course_title="Test",
            section="1",
            student_count="10",
            teacher_name="Dr. Teacher",
            room_number="B101",
            exam_index="M1",
            invigilator_1="DemoFragment",
            invigilator_2="",
            raw={},
        )
        result = process_schedule_rows([row])
        self.assertEqual(len(result.assignments), 0)
        self.assertTrue(any(i.issue_code == "PARSER_FRAGMENT_QUARANTINED" for i in result.issues))

    def test_parser_cleans_didi_prefix_and_preserves_raw(self):
        row = NormalizedScheduleRow(
            row_index=2,
            exam_day="Sunday",
            exam_date="31-May-26",
            time="9.00-11.00",
            course_code="EGREME5130",
            course_title="Maintaidemo_alphaity",
            section="1",
            student_count="5",
            teacher_name="Dr. Demo Teacher",
            room_number="ME211",
            exam_index="M9",
            invigilator_1="Mr. Demo Staff Zeta",
            invigilator_2="didi Mr. Demo Staff Epsilon",
            raw={},
        )
        result = process_schedule_rows([row])
        polluted = [a for a in result.assignments if a["staff_name_raw"].lower().startswith("didi")]
        self.assertEqual(len(polluted), 1)
        self.assertEqual(polluted[0]["staff_name_raw"], "didi Mr. Demo Staff Epsilon")
        self.assertIn("Mr.", polluted[0]["staff_name_effective"])


class ChartDutyCountReconciliationTests(TestCase):
    def test_standby_s52_counts_toward_official_chart_duty_codes(self):
        row = _demo_alpha_chart_row()
        codes = official_chart_duty_codes_from_cells(row.cells)
        self.assertEqual(codes, DEMO_ALPHA_CODES)
        self.assertEqual(len(codes), 5)

    def test_chart_duty_count_mismatch_uses_all_official_codes_including_standby(self):
        processor = process_schedule_rows([])
        chart = StaffDutyChartParseResult(chart_found=True, rows=[_demo_alpha_chart_row()], column_meta=[], source_pages=[32])
        reconciliation = reconcile_schedule_with_chart(processor, chart)
        mismatch_issues = [i for i in reconciliation.issues if i.issue_code == "CHART_DUTY_COUNT_MISMATCH"]
        self.assertEqual(mismatch_issues, [])

    def test_chart_duty_count_mismatch_flagged_when_declared_count_wrong(self):
        processor = process_schedule_rows([])
        chart = StaffDutyChartParseResult(
            chart_found=True,
            rows=[_demo_alpha_chart_row(duty_count=3)],
            column_meta=[],
            source_pages=[32],
        )
        reconciliation = reconcile_schedule_with_chart(processor, chart)
        mismatch_issues = [i for i in reconciliation.issues if i.issue_code == "CHART_DUTY_COUNT_MISMATCH"]
        self.assertEqual(len(mismatch_issues), 1)


class DemoAlphaDutyReconciliationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_parser_recon_head")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.demo_alpha_user = User.objects.create_user(
            username="demo_alpha.toubi.recon",
            email="demo_alpha.toubi@example.com",
            password="testpass123",
        )
        cls.demo_alpha_profile = StaffProfile.objects.create(
            user=cls.demo_alpha_user,
            name="Demo Staff Alpha",
            email="demo_alpha.toubi@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.cycle = InvigilationCycle.objects.create(
            title="Parser Recon Cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.head,
            status=InvigilationCycle.STATUS_PUBLISHED,
            extraction_confirmed_at=timezone.now(),
        )
        cls.extraction_run = PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
            blocking_issue_count=0,
        )
        chart_row = StaffDutyChartRow.objects.create(
            extraction_run=cls.extraction_run,
            serial_number="42",
            staff_name_raw="Mr. Demo Staff Alpha",
            mobile_number="90000105",
            duty_count=5,
            staff_profile=cls.demo_alpha_profile,
            match_status=InvigilationAssignment.MATCH_MATCHED,
            source_page=32,
        )
        classifications = {
            "M26": CLASS_REGULAR_EXAM_INDEX,
            "S52": CLASS_STANDBY_DUTY,
            "E59": CLASS_REGULAR_EXAM_INDEX,
            "M112": CLASS_REGULAR_EXAM_INDEX,
            "C57": CLASS_REGULAR_EXAM_INDEX,
        }
        for idx, code in enumerate(DEMO_ALPHA_CODES):
            StaffDutyChartCell.objects.create(
                chart_row=chart_row,
                column_index=idx,
                date_label="31-May",
                session_label="9.00-11.00",
                duty_code_raw=code,
                duty_code_normalized=code,
                code_classification=classifications[code],
            )

        session = ExamSession.objects.create(
            cycle=cls.cycle,
            exam_day="Sunday",
            exam_date=date(2026, 5, 31),
            start_time=time(9, 0),
            sort_key="2026-05-31T09:00",
        )
        for code in ("M26", "E59"):
            duty = ExamDuty.objects.create(
                cycle=cls.cycle,
                session=session,
                course_code=f"EG{code}",
                course_title=f"Course {code}",
                room_number="B201",
                exam_index=code,
                source_row_index=int(code[1:]),
            )
            StaffDutyChartCell.objects.filter(
                chart_row=chart_row,
                duty_code_normalized=code,
            ).update(linked_exam_duty=duty)
            InvigilationAssignment.objects.create(
                cycle=cls.cycle,
                exam_duty=duty,
                role=InvigilationAssignment.ROLE_INVIGILATOR_1,
                staff_name_raw="Mr. Demo Staff Alpha",
                staff_profile=cls.demo_alpha_profile,
                match_status=InvigilationAssignment.MATCH_MATCHED,
                status=InvigilationAssignment.STATUS_ACTIVE,
            )

    def test_demo_alpha_chart_row_has_five_codes_and_duty_count(self):
        report = build_staff_duty_reconciliation_report(self.cycle)
        demo_alpha = next(row for row in report.rows if "staff alpha" in row.chart_staff_name_raw.casefold())
        self.assertEqual(demo_alpha.chart_duty_codes, DEMO_ALPHA_CODES)
        self.assertEqual(demo_alpha.chart_code_count, 5)
        self.assertEqual(demo_alpha.duty_count_declared, 5)

    def test_my_duties_shows_five_chart_confirmed_codes_for_demo_alpha(self):
        items = query_services.my_invigilation_duty_items(self.demo_alpha_user, cycle=self.cycle)
        codes = {item.duty_code for item in items}
        self.assertEqual(codes, set(DEMO_ALPHA_CODES))
        self.assertEqual(query_services.my_invigilation_chart_duty_count(self.demo_alpha_user, cycle=self.cycle), 5)

    def test_standby_code_visible_without_fake_exam_duty(self):
        items = query_services.my_invigilation_duty_items(self.demo_alpha_user, cycle=self.cycle)
        standby = next(item for item in items if item.duty_code == "S52")
        self.assertEqual(standby.display_status, query_services.DISPLAY_STANDBY)
        self.assertFalse(ExamDuty.objects.filter(cycle=self.cycle, exam_index="S52").exists())

    def test_detail_pending_for_unlinked_regular_code(self):
        items = query_services.my_invigilation_duty_items(self.demo_alpha_user, cycle=self.cycle)
        pending = next(item for item in items if item.duty_code == "M112")
        self.assertEqual(pending.display_status, query_services.DISPLAY_DETAIL_PENDING)


class DemoGammaResolutionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_demo_gamma_head")
        cls.cycle = InvigilationCycle.objects.create(
            title="DemoGamma Cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.head,
            status=InvigilationCycle.STATUS_NEEDS_REVIEW,
        )

    def test_demo_gamma_resolves_by_utas_email(self):
        resolved, profile_id = resolve_demo_gamma_canonical_profile(
            cycle=self.cycle,
            actor=self.head,
            dry_run=False,
        )
        self.assertTrue(resolved)
        profile = StaffProfile.objects.get(pk=profile_id)
        self.assertEqual(profile.email.casefold(), "demo.staff.gamma@example.com")
        self.assertTrue(
            AuditLog.objects.filter(action="INVIGILATION_DEMO_GAMMA_CANONICAL_PROFILE_RESOLVED").exists()
        )

    def test_demo_gamma_prefers_existing_utas_email_over_microsoft(self):
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        existing = User.objects.create_user(
            username="demo.staff.gamma",
            email="demo.staff.gamma@example.com",
            password="testpass123",
        )
        profile = StaffProfile.objects.create(
            user=existing,
            name="Mr. Demo Staff Gamma",
            email="demo.staff.gamma@example.com",
            role=role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        resolved, profile_id = resolve_demo_gamma_canonical_profile(
            cycle=self.cycle,
            actor=self.head,
            dry_run=False,
        )
        self.assertTrue(resolved)
        self.assertEqual(profile_id, profile.pk)


class ReconciliationApplyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_recon_apply_head")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.cycle = InvigilationCycle.objects.create(
            title="Apply Cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.head,
            status=InvigilationCycle.STATUS_PUBLISHED,
        )
        cls.extraction_run = PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
        )
        cls.confirmed_alias = InvigilationStaffNameAlias.objects.create(
            raw_name="Mr. Demo Staff Alpha",
            normalized_name="demo_alpha al toobi",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            staff_profile=StaffProfile.objects.create(
                user=User.objects.create_user(
                    username="demo_alpha.alias",
                    email="demo_alpha.alias@example.com",
                    password="testpass123",
                ),
                name="Demo Staff Alpha",
                email="demo_alpha.alias@example.com",
                role=role,
                unit=SHARED_UNIT,
                branch=SHARED_BRANCH,
            ),
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
            source=InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
        )
        InvigilationStaffNameMatch.objects.create(
            cycle=cls.cycle,
            raw_name="DemoFragment",
            normalized_name=normalize_invigilator_name("DemoFragment"),
            status=InvigilationStaffNameMatch.STATUS_PENDING,
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
        )
        session = ExamSession.objects.create(
            cycle=cls.cycle,
            exam_day="Sunday",
            exam_date=date(2026, 5, 31),
            start_time=time(9, 0),
            sort_key="2026-05-31T09:00",
        )
        duty = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO3100",
            course_title="Test",
            room_number="B101",
            exam_index="M1",
            source_row_index=1,
        )
        InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw="DemoFragment",
            status=InvigilationAssignment.STATUS_ACTIVE,
        )

    def test_apply_quarantines_demo_fragment_and_writes_audit(self):
        run_staff_duty_reconciliation(
            cycle=self.cycle,
            actor=self.head,
            dry_run=False,
            resolve_demo_gamma=False,
        )
        match = InvigilationStaffNameMatch.objects.get(cycle=self.cycle, raw_name="DemoFragment")
        self.assertEqual(match.status, InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED)
        self.assertIn("FRAGMENT_QUARANTINED", match.remarks)
        self.assertFalse(
            InvigilationAssignment.objects.filter(
                cycle=self.cycle,
                staff_name_raw="DemoFragment",
                status=InvigilationAssignment.STATUS_ACTIVE,
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(action="INVIGILATION_PARSER_FRAGMENT_QUARANTINED").exists()
        )

    def test_confirmed_alias_not_destroyed_by_reconciliation(self):
        run_staff_duty_reconciliation(
            cycle=self.cycle,
            actor=self.head,
            dry_run=False,
            resolve_demo_gamma=False,
        )
        alias = InvigilationStaffNameAlias.objects.get(pk=self.confirmed_alias.pk)
        self.assertEqual(alias.status, InvigilationStaffNameAlias.STATUS_ACTIVE)
