from __future__ import annotations

from datetime import date, time
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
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
)
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key
from apps.exams_invigilation.teams_verified_reconciliation import (
    ACTION_CREATE,
    ACTION_INPUT_CONFLICT,
    ACTION_LINK,
    ACTION_MANUAL,
    ACTION_SKIP_CONFIRMED,
    ACTION_SKIP_NOT_APPROVED,
    ACTION_SKIP_UNRESOLVED,
    ALIAS_NOTES,
    DEFAULT_UNIT,
    apply_approved_raw_name_filter,
    build_teams_verified_reconciliation_report,
    load_approved_raw_names,
    map_teams_verified_unit,
    parse_teams_verified_mapping_file,
    run_teams_verified_reconciliation,
)
from apps.workflows.models import AuditLog
from tests.test_exams_invigilation_permissions import SHARED_BRANCH, SHARED_UNIT, _create_ac_head_user

User = get_user_model()

FIXTURE_PATH = (
    Path(__file__).resolve().parent / "fixtures" / "invigilation_teams_verified_mapping_sample.txt"
)


class TeamsVerifiedMappingParserTests(TestCase):
    def test_parser_extracts_core_fields(self):
        parsed = parse_teams_verified_mapping_file(FIXTURE_PATH.read_text(encoding="utf-8"))
        demo_staff = next(row for row in parsed.rows if row.raw_extracted_name == "Dr. Demoalpha R.")
        self.assertEqual(demo_staff.teams_display_name, "Dr. Demo Alpha Person")
        self.assertEqual(demo_staff.teams_email, "demo.alpha@example.com")
        self.assertEqual(demo_staff.job_title, "Lecturer")
        self.assertEqual(demo_staff.work_phone, "6205")
        self.assertEqual(demo_staff.work_location, "CE201")

    def test_unit_mapping_and_default(self):
        unit, defaulted, _ = map_teams_verified_unit("Engineering Department / Mechanical")
        self.assertEqual(unit, DEFAULT_UNIT)
        self.assertFalse(defaulted)

        unit, defaulted, _ = map_teams_verified_unit("Engineering Department / Civil & Arch")
        self.assertEqual(unit, "Civil & Architectural Engineering")
        self.assertFalse(defaulted)

        unit, defaulted, note = map_teams_verified_unit(
            "Engineering & Technology Department / Electrical, Electronic An"
        )
        self.assertEqual(unit, "Electrical, Electronics & Computer Engineering")
        self.assertFalse(defaulted)

        unit, defaulted, note = map_teams_verified_unit("")
        self.assertEqual(unit, DEFAULT_UNIT)
        self.assertTrue(defaulted)
        self.assertIn("defaulted", note.casefold())

    def test_duplicate_raw_extracted_name_is_input_conflict(self):
        parsed = parse_teams_verified_mapping_file(FIXTURE_PATH.read_text(encoding="utf-8"))
        self.assertIn("Mr. Duplicate Raw Name", parsed.input_conflicts)
        self.assertEqual(len(parsed.input_conflicts["Mr. Duplicate Raw Name"]), 2)


class TeamsVerifiedReconciliationCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("teams_verified_head")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.existing_user = User.objects.create_user(
            username="demo.alpha",
            email="demo.alpha@example.com",
            password="testpass123",
        )
        cls.existing_profile = StaffProfile.objects.create(
            user=cls.existing_user,
            name="Dr. Demo Alpha Person",
            email="demo.alpha@example.com",
            role=role,
            unit=DEFAULT_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.cycle = InvigilationCycle.objects.create(
            title="Teams Verified Cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.head,
            status=InvigilationCycle.STATUS_NEEDS_REVIEW,
            extraction_confirmed_at=timezone.now(),
        )
        PdfExtractionRun.objects.create(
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
        duty = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO4100",
            course_title="Teams Verified",
            room_number="B410",
            exam_index="T1",
            source_row_index=0,
        )
        cls.raw_demo_alpha = "Dr. Demoalpha R."
        cls.raw_new = "Mr. New Teams Hire"
        cls.raw_variant_a = "Ms. Demo Variant Person"
        cls.raw_variant_b = "Demo Variant Person"
        cls.assignment_demo_alpha = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.raw_demo_alpha,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        duty2 = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO4101",
            course_title="Teams New Hire",
            room_number="B411",
            exam_index="T2",
            source_row_index=1,
        )
        cls.assignment_new = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty2,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.raw_new,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        duty3 = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO4102",
            course_title="Variant A",
            room_number="B412",
            exam_index="T3",
            source_row_index=2,
        )
        duty4 = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO4103",
            course_title="Variant B",
            room_number="B413",
            exam_index="T4",
            source_row_index=3,
        )
        cls.assignment_variant_a = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty3,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.raw_variant_a,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty4,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.raw_variant_b,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        InvigilationStaffNameMatch.objects.create(
            cycle=cls.cycle,
            raw_name=cls.raw_demo_alpha,
            normalized_name=invigilator_identity_key(cls.raw_demo_alpha),
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
        )
        InvigilationStaffNameMatch.objects.create(
            cycle=cls.cycle,
            raw_name=cls.raw_new,
            normalized_name=invigilator_identity_key(cls.raw_new),
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
        )

    def test_dry_run_links_existing_profile_by_email(self):
        report = build_teams_verified_reconciliation_report(cycle=self.cycle, input_path=FIXTURE_PATH)
        demo_alpha = next(row for row in report.rows if row.raw_extracted_name == self.raw_demo_alpha)
        self.assertEqual(demo_alpha.action, ACTION_LINK)
        self.assertEqual(demo_alpha.profile_id, self.existing_profile.pk)

    def test_dry_run_proposes_create_for_missing_profile(self):
        report = build_teams_verified_reconciliation_report(cycle=self.cycle, input_path=FIXTURE_PATH)
        new_hire = next(row for row in report.rows if row.raw_extracted_name == self.raw_new)
        self.assertEqual(new_hire.action, ACTION_CREATE)

    def test_dry_run_marks_input_conflict_rows(self):
        report = build_teams_verified_reconciliation_report(cycle=self.cycle, input_path=FIXTURE_PATH)
        dupes = [row for row in report.rows if row.raw_extracted_name == "Mr. Duplicate Raw Name"]
        self.assertEqual(len(dupes), 2)
        self.assertTrue(all(row.action == ACTION_INPUT_CONFLICT for row in dupes))

    def test_dry_run_writes_audit_event(self):
        before = AuditLog.objects.filter(
            action="INVIGILATION_TEAMS_VERIFIED_STAFF_RECONCILIATION_DRY_RUN"
        ).count()
        run_teams_verified_reconciliation(cycle=self.cycle, input_path=FIXTURE_PATH, apply=False, actor=self.head)
        self.assertEqual(
            AuditLog.objects.filter(action="INVIGILATION_TEAMS_VERIFIED_STAFF_RECONCILIATION_DRY_RUN").count(),
            before + 1,
        )

    def test_apply_creates_profile_and_confirms_match_preserving_raw_name(self):
        before_users = User.objects.count()
        report = run_teams_verified_reconciliation(
            cycle=self.cycle,
            input_path=FIXTURE_PATH,
            apply=True,
            actor=self.head,
            approved_raw_names={self.raw_new},
        )
        self.assertGreaterEqual(report.applied_created, 1)
        self.assertGreater(User.objects.count(), before_users)
        self.assignment_new.refresh_from_db()
        self.assertEqual(self.assignment_new.staff_name_raw, self.raw_new)
        self.assertIsNotNone(self.assignment_new.staff_profile_id)
        profile = StaffProfile.objects.get(email="new.teams.hire@example.com")
        self.assertEqual(profile.unit, "Civil & Architectural Engineering")
        self.assertEqual(profile.branch, SHARED_BRANCH)
        self.assertTrue(profile.user.check_password("") is False)
        self.assertFalse(profile.user.has_usable_password())
        self.assertTrue(AuditLog.objects.filter(action="INVIGILATION_TEAMS_VERIFIED_PROFILE_CREATED").exists())
        self.assertTrue(AuditLog.objects.filter(action="INVIGILATION_TEAMS_VERIFIED_MATCH_APPLIED").exists())

    def test_apply_links_existing_and_creates_alias(self):
        run_teams_verified_reconciliation(
            cycle=self.cycle,
            input_path=FIXTURE_PATH,
            apply=True,
            actor=self.head,
            approved_raw_names={self.raw_demo_alpha},
        )
        self.assignment_demo_alpha.refresh_from_db()
        self.assertEqual(self.assignment_demo_alpha.staff_profile_id, self.existing_profile.pk)
        self.assertEqual(self.assignment_demo_alpha.staff_name_raw, self.raw_demo_alpha)
        alias = InvigilationStaffNameAlias.objects.filter(
            normalized_name=invigilator_identity_key(self.raw_demo_alpha),
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        ).first()
        self.assertIsNotNone(alias)
        self.assertIn(ALIAS_NOTES, alias.notes)

    def test_skip_confirmed_and_left_unresolved(self):
        InvigilationStaffNameMatch.objects.filter(cycle=self.cycle, raw_name=self.raw_demo_alpha).update(
            status=InvigilationStaffNameMatch.STATUS_CONFIRMED,
            staff_profile=self.existing_profile,
            confirmed_by=self.head,
            confirmed_at=timezone.now(),
        )
        report = build_teams_verified_reconciliation_report(cycle=self.cycle, input_path=FIXTURE_PATH)
        demo_alpha = next(row for row in report.rows if row.raw_extracted_name == self.raw_demo_alpha)
        self.assertEqual(demo_alpha.action, ACTION_SKIP_CONFIRMED)

        InvigilationStaffNameMatch.objects.filter(cycle=self.cycle, raw_name=self.raw_new).update(
            status=InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
            confirmed_by=self.head,
            confirmed_at=timezone.now(),
            remarks="External",
        )
        report = build_teams_verified_reconciliation_report(cycle=self.cycle, input_path=FIXTURE_PATH)
        new_hire = next(row for row in report.rows if row.raw_extracted_name == self.raw_new)
        self.assertEqual(new_hire.action, ACTION_SKIP_UNRESOLVED)

    def test_management_command_dry_run(self):
        call_command(
            "reconcile_invigilation_teams_verified_staff",
            str(self.cycle.pk),
            str(FIXTURE_PATH),
            "--dry-run",
        )

    def test_gitignore_excludes_teams_verified_mapping_files(self):
        gitignore = (Path(__file__).resolve().parents[1] / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("invigilation_teams_verified_mapping_*.txt", gitignore)
        self.assertIn("invigilation_teams_verified_approved_*.txt", gitignore)

    def test_approved_manifest_blocks_unlisted_apply_rows(self):
        report = build_teams_verified_reconciliation_report(cycle=self.cycle, input_path=FIXTURE_PATH)
        approved = {self.raw_demo_alpha}
        blocked = apply_approved_raw_name_filter(report.rows, approved)
        self.assertGreater(blocked, 0)
        demo_alpha = next(row for row in report.rows if row.raw_extracted_name == self.raw_demo_alpha)
        new_hire = next(row for row in report.rows if row.raw_extracted_name == self.raw_new)
        self.assertEqual(demo_alpha.action, ACTION_LINK)
        self.assertEqual(new_hire.action, ACTION_SKIP_NOT_APPROVED)

    def test_apply_requires_approved_manifest(self):
        with self.assertRaises(ValueError):
            run_teams_verified_reconciliation(
                cycle=self.cycle,
                input_path=FIXTURE_PATH,
                apply=True,
                actor=self.head,
            )
