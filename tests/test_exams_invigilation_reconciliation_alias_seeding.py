from __future__ import annotations

from datetime import date, time
from pathlib import Path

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
)
from apps.exams_invigilation.reconciliation_alias_seeding import (
    ACTION_MANUAL,
    ACTION_SEED,
    ACTION_SKIP_CONFIRMED,
    ACTION_SKIP_CONFLICT,
    ACTION_SKIP_NOT_APPROVED,
    CONFIDENCE_HIGH,
    apply_alias_seed_rows,
    apply_approved_raw_name_filter,
    build_alias_seed_report,
    build_reconciliation_profile_pool,
    load_approved_raw_names,
    propose_alias_seed_rows,
    run_alias_seed_command,
)
from apps.exams_invigilation.services import query_services, staff_matching_review_services
from apps.exams_invigilation.services.staff_matching import normalize_invigilator_name
from apps.workflows.models import AuditLog
from tests.test_exams_invigilation_permissions import SHARED_BRANCH, SHARED_UNIT, _create_ac_head_user

User = get_user_model()

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "teams_staff_reconciliation_sample.txt"
RECONCILIATION_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "teams_staff_alias_seed_pool.txt"
APPROVED_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "invigilation_alias_seed_approved_sample.txt"


class InvigilationReconciliationAliasSeedingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_alias_seed_head")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})

        cls.pool_user = User.objects.create_user(
            username="demo.pool.person",
            email="demo.pool.person@example.com",
            password="testpass123",
        )
        cls.pool_profile = StaffProfile.objects.create(
            user=cls.pool_user,
            name="Dr.Demo Pool Person",
            email="demo.pool.person@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )

        cls.cycle = InvigilationCycle.objects.create(
            title="Alias Seed Cycle",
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
            course_code="EGCO3200",
            course_title="Alias Seed",
            room_number="B220",
            exam_index="A1",
            source_row_index=0,
        )
        cls.raw_name = "Dr. Demo Pool Person"
        cls.normalized = normalize_invigilator_name(cls.raw_name)
        cls.assignment = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.raw_name,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        staff_matching_review_services.sync_staff_name_matches_for_cycle(cls.cycle)

    def _write_pool_fixture(self) -> Path:
        RECONCILIATION_FIXTURE.write_text(
            FIXTURE_PATH.read_text(encoding="utf-8").replace(
                "sample.alpha@example.com",
                "demo.pool.person@example.com",
            ).replace(
                "Dr. Sample Alpha Person",
                "Dr.Demo Pool Person",
            ),
            encoding="utf-8",
        )
        return RECONCILIATION_FIXTURE

    def _write_approved_fixture(self, *, include_demo_person: bool = True) -> Path:
        lines = [self.raw_name] if include_demo_person else ["Dr. Someone Else"]
        APPROVED_FIXTURE.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return APPROVED_FIXTURE

    def test_dry_run_does_not_modify_database(self):
        path = self._write_pool_fixture()
        before_aliases = InvigilationStaffNameAlias.objects.count()
        before_confirmed = InvigilationStaffNameMatch.objects.filter(
            cycle=self.cycle,
            status=InvigilationStaffNameMatch.STATUS_CONFIRMED,
        ).count()
        report = run_alias_seed_command(cycle=self.cycle, input_path=path, apply=False)
        self.assertEqual(InvigilationStaffNameAlias.objects.count(), before_aliases)
        self.assertEqual(
            InvigilationStaffNameMatch.objects.filter(
                cycle=self.cycle,
                status=InvigilationStaffNameMatch.STATUS_CONFIRMED,
            ).count(),
            before_confirmed,
        )
        seed_rows = [r for r in report.proposals if r.proposed_action == ACTION_SEED]
        self.assertGreaterEqual(len(seed_rows), 1)

    def test_high_confidence_row_can_be_applied(self):
        path = self._write_pool_fixture()
        approved_path = self._write_approved_fixture()
        report = build_alias_seed_report(cycle=self.cycle, input_path=path)
        apply_approved_raw_name_filter(report.proposals, load_approved_raw_names(approved_path))
        applied = apply_alias_seed_rows(
            user=self.head,
            cycle=self.cycle,
            proposals=report.proposals,
            approved_raw_names=load_approved_raw_names(approved_path),
            only_high_confidence=False,
        )
        self.assertEqual(applied.applied_count, 1)
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.staff_profile_id, self.pool_profile.pk)
        self.assertEqual(self.assignment.staff_name_raw, self.raw_name)
        self.assertTrue(
            InvigilationStaffNameAlias.objects.filter(
                raw_name=self.raw_name,
                staff_profile=self.pool_profile,
                status=InvigilationStaffNameAlias.STATUS_ACTIVE,
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(action="INVIGILATION_STAFF_ALIAS_RECONCILIATION_SEEDED").exists()
        )

    def test_confirmed_rows_are_skipped(self):
        path = self._write_pool_fixture()
        staff_matching_review_services.confirm_staff_name_match(
            user=self.head,
            cycle=self.cycle,
            normalized_name=self.normalized,
            staff_profile_id=self.pool_profile.pk,
        )
        report = build_alias_seed_report(cycle=self.cycle, input_path=path)
        row = next(r for r in report.proposals if r.raw_name == self.raw_name)
        self.assertEqual(row.proposed_action, ACTION_SKIP_CONFIRMED)

    def test_left_unresolved_rows_are_skipped(self):
        path = self._write_pool_fixture()
        staff_matching_review_services.leave_staff_name_unresolved(
            user=self.head,
            cycle=self.cycle,
            normalized_name=self.normalized,
            remarks="Keep unresolved",
        )
        report = build_alias_seed_report(cycle=self.cycle, input_path=path)
        row = next(r for r in report.proposals if r.raw_name == self.raw_name)
        self.assertEqual(row.proposed_action, ACTION_SKIP_CONFIRMED)
        self.assertIn("unresolved", row.skip_detail.casefold())

    def test_demo_gamma_remains_manual_review(self):
        InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name="Mr. Demo Staff Gamma",
            normalized_name=normalize_invigilator_name("Mr. Demo Staff Gamma"),
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
        )
        pool, manual_emails = build_reconciliation_profile_pool(self._write_pool_fixture())
        proposals = propose_alias_seed_rows(
            cycle=self.cycle,
            pool=pool,
            manual_review_emails=manual_emails | {"demo.staff.gamma@example.com"},
        )
        row = next(r for r in proposals if "staff gamma" in r.raw_name.casefold())
        self.assertEqual(row.proposed_action, ACTION_MANUAL)

    def test_conflicting_active_alias_is_skip_conflict(self):
        path = self._write_pool_fixture()
        other_user = User.objects.create_user(
            username="other.alias.user",
            email="other.alias.user@example.com",
            password="testpass123",
        )
        role = self.pool_profile.role
        other_profile = StaffProfile.objects.create(
            user=other_user,
            name="Other Profile",
            email="other.alias.user@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        InvigilationStaffNameAlias.objects.create(
            raw_name=self.raw_name,
            normalized_name=self.normalized,
            staff_profile=other_profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            source=InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )
        report = build_alias_seed_report(cycle=self.cycle, input_path=path)
        row = next(r for r in report.proposals if r.raw_name == self.raw_name)
        self.assertEqual(row.proposed_action, ACTION_SKIP_CONFLICT)

    def test_apply_does_not_create_users_or_profiles(self):
        path = self._write_pool_fixture()
        approved_path = self._write_approved_fixture()
        users_before = User.objects.count()
        profiles_before = StaffProfile.objects.count()
        run_alias_seed_command(
            cycle=self.cycle,
            input_path=path,
            apply=True,
            approved_raw_names_path=approved_path,
            actor=self.head,
        )
        self.assertEqual(User.objects.count(), users_before)
        self.assertEqual(StaffProfile.objects.count(), profiles_before)

    def test_my_duties_after_apply_and_publish(self):
        path = self._write_pool_fixture()
        approved_path = self._write_approved_fixture()
        run_alias_seed_command(
            cycle=self.cycle,
            input_path=path,
            apply=True,
            approved_raw_names_path=approved_path,
            actor=self.head,
        )
        self.assignment.status = InvigilationAssignment.STATUS_ACTIVE
        self.assignment.save(update_fields=["status"])
        self.cycle.status = InvigilationCycle.STATUS_PUBLISHED
        self.cycle.save(update_fields=["status"])
        duties = list(query_services.my_invigilation_assignments(self.pool_user, cycle=self.cycle))
        self.assertEqual(len(duties), 1)
        self.assertEqual(duties[0].staff_name_raw, self.raw_name)

    def test_ambiguous_substring_names_stay_manual_review(self):
        """A partial token embedded in a surname must not trigger auto-seeding."""
        from apps.exams_invigilation.reconciliation_alias_seeding import ReconciliationProfileRef

        role = self.pool_profile.role
        wrong_user = User.objects.create_user(
            username="demo.substring.wrong",
            email="demo.substring.wrong@example.com",
            password="testpass123",
        )
        wrong_profile = StaffProfile.objects.create(
            user=wrong_user,
            name="Kora Kala Betara",
            email="demo.substring.wrong@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        raw = "Mr. Kora Kalarin Alphara"
        InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name=raw,
            normalized_name=normalize_invigilator_name(raw),
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
        )
        pool = {
            wrong_profile.pk: ReconciliationProfileRef(
                profile_id=wrong_profile.pk,
                profile=wrong_profile,
                teams_name="Kora Kala Betara",
                email="demo.substring.wrong@example.com",
                reconciliation_status="MATCHED_BY_EMAIL",
            ),
        }
        proposals = propose_alias_seed_rows(
            cycle=self.cycle,
            pool=pool,
            manual_review_emails=set(),
        )
        row = next(r for r in proposals if r.raw_name == raw)
        self.assertEqual(row.proposed_action, ACTION_MANUAL)

    def test_glued_title_profile_name_scores_exact_match(self):
        """A glued title should exact-match the same fictional spaced name."""
        from apps.exams_invigilation.reconciliation_alias_seeding import _score_raw_to_target

        score, reason = _score_raw_to_target("Dr. Demo Pool Person", "Dr.Demo Pool Person")
        self.assertEqual(score, 1.0)
        self.assertEqual(reason, "exact normalized match")

    def test_approved_file_excludes_unlisted_seed_rows(self):
        path = self._write_pool_fixture()
        approved_path = self._write_approved_fixture(include_demo_person=False)
        report = run_alias_seed_command(
            cycle=self.cycle,
            input_path=path,
            apply=False,
            approved_raw_names_path=approved_path,
        )
        row = next(r for r in report.proposals if r.raw_name == self.raw_name)
        self.assertEqual(row.proposed_action, ACTION_SKIP_NOT_APPROVED)
        self.assertEqual(report.approved_apply_count, 0)

    def test_apply_only_approved_rows(self):
        path = self._write_pool_fixture()
        approved_path = self._write_approved_fixture(include_demo_person=True)
        report = run_alias_seed_command(
            cycle=self.cycle,
            input_path=path,
            apply=True,
            approved_raw_names_path=approved_path,
            actor=self.head,
        )
        self.assertEqual(report.applied_count, 1)
        self.assertEqual(report.approved_apply_count, 1)

    def test_demo_cleanup_does_not_seed_to_unrelated_profile(self):
        from apps.exams_invigilation.reconciliation_alias_seeding import (
            ReconciliationProfileRef,
            propose_alias_seed_rows,
        )

        role = self.pool_profile.role
        wrong_user = User.objects.create_user(
            username="demo_cleanup.wrong.user",
            email="demo_cleanup.wrong.user@example.com",
            password="testpass123",
        )
        wrong_profile = StaffProfile.objects.create(
            user=wrong_user,
            name="Demo Korian Vela Betara",
            email="demo_cleanup.wrong.user@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        raw = "Mr. Demo Korian Vela Alphara"
        InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name=raw,
            normalized_name=normalize_invigilator_name(raw),
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
        )
        pool = {
            wrong_profile.pk: ReconciliationProfileRef(
                profile_id=wrong_profile.pk,
                profile=wrong_profile,
                teams_name="Demo Korian Vela Betara",
                email="demo_cleanup.wrong.user@example.com",
                reconciliation_status="MATCHED_BY_EMAIL",
            ),
        }
        proposals = propose_alias_seed_rows(cycle=self.cycle, pool=pool, manual_review_emails=set())
        row = next(r for r in proposals if r.raw_name == raw)
        self.assertEqual(row.proposed_action, ACTION_MANUAL)

    def tearDown(self):
        if RECONCILIATION_FIXTURE.exists():
            RECONCILIATION_FIXTURE.unlink()
        if APPROVED_FIXTURE.exists():
            APPROVED_FIXTURE.unlink()
