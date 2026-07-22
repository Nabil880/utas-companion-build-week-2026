from __future__ import annotations

from datetime import date, time

from django.contrib.auth import get_user_model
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
)
from apps.exams_invigilation.services import staff_alias_services, staff_matching_review_services
from apps.exams_invigilation.services.fragment_assignment_services import (
    suppress_fragment_draft_assignments_for_cycle,
)
from apps.exams_invigilation.services.publish_services import publish_cycle
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key
from apps.exams_invigilation.services.staff_name_correction_report import (
    build_staff_name_correction_report,
    export_staff_name_correction_report_csv,
)
from apps.workflows.models import AuditLog
from tests.test_exams_invigilation_permissions import SHARED_BRANCH, SHARED_UNIT, _create_ac_head_user, _create_staff_user

User = get_user_model()


class SavedMappingAutoApplyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_auto_apply_head")
        cls.staff = _create_staff_user("invig_auto_apply_staff", "Regular Staff")
        cls.role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.target_user = User.objects.create_user(
            username="mapped.invigilator",
            email="mapped.invigilator@example.com",
            password="testpass123",
        )
        cls.target_profile = StaffProfile.objects.create(
            user=cls.target_user,
            name="Mapped Invigilator Person",
            email="mapped.invigilator@example.com",
            role=cls.role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.cycle = InvigilationCycle.objects.create(
            title="Auto-apply cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.head,
            status=InvigilationCycle.STATUS_EXTRACTED,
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
            course_code="EGCO3000",
            exam_index="M1",
            source_row_index=1,
        )
        cls.raw_name = "Mr. PDF Spelling Variant"
        cls.normalized = invigilator_identity_key(cls.raw_name)
        cls.assignment = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.raw_name,
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        InvigilationStaffNameAlias.objects.create(
            raw_name=cls.raw_name,
            normalized_name=cls.normalized,
            staff_profile=cls.target_profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            source=InvigilationStaffNameAlias.SOURCE_IMPORTED,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )

    def test_auto_apply_updates_assignment_match_and_audit(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        result = staff_alias_services.apply_saved_aliases_to_cycle(
            user=self.head,
            cycle=self.cycle,
            auto_apply=True,
        )
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.staff_profile_id, self.target_profile.pk)
        self.assertEqual(self.assignment.match_status, InvigilationAssignment.MATCH_ALIAS_MATCHED)
        self.assertEqual(self.assignment.staff_name_raw, self.raw_name)
        self.assertEqual(result.match_updates, 1)
        self.assertTrue(
            AuditLog.objects.filter(action="INVIGILATION_SAVED_STAFF_MAPPINGS_AUTO_APPLIED").exists()
        )

    def test_manual_reapply_uses_repair_audit_action(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        staff_alias_services.apply_saved_aliases_to_cycle(
            user=self.head,
            cycle=self.cycle,
            auto_apply=False,
        )
        self.assertTrue(
            AuditLog.objects.filter(action="INVIGILATION_STAFF_ALIAS_APPLIED_TO_CYCLE").exists()
        )

    def test_conflicted_mapping_not_applied(self):
        InvigilationStaffNameAlias.objects.filter(
            normalized_name=self.normalized,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        ).update(status=InvigilationStaffNameAlias.STATUS_CONFLICTED)
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        staff_alias_services.apply_saved_aliases_to_cycle(
            user=self.head, cycle=self.cycle, auto_apply=True
        )
        self.assignment.refresh_from_db()
        self.assertIsNone(self.assignment.staff_profile_id)

    def test_confirmed_mapping_not_overwritten(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        match = InvigilationStaffNameMatch.objects.get(
            cycle=self.cycle, normalized_name=self.normalized
        )
        other = StaffProfile.objects.create(
            user=User.objects.create_user(username="confirmed.other", email="other@example.com", password="x"),
            name="Confirmed Other",
            email="other@example.com",
            role=self.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        match.status = InvigilationStaffNameMatch.STATUS_CONFIRMED
        match.staff_profile = other
        match.save()
        self.assignment.staff_profile = other
        self.assignment.match_status = InvigilationAssignment.MATCH_CONFIRMED
        self.assignment.save()
        staff_alias_services.apply_saved_aliases_to_cycle(
            user=self.head, cycle=self.cycle, auto_apply=True
        )
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.staff_profile_id, other.pk)

    def test_fragment_left_unresolved_not_auto_applied(self):
        fragment_raw = "DemoFragment"
        duty = ExamDuty.objects.create(
            cycle=self.cycle,
            session=ExamSession.objects.filter(cycle=self.cycle).first(),
            course_code="EGCO3001",
            exam_index="M2",
            source_row_index=2,
        )
        fragment_assignment = InvigilationAssignment.objects.create(
            cycle=self.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=fragment_raw,
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        InvigilationStaffNameAlias.objects.create(
            raw_name=fragment_raw,
            normalized_name=invigilator_identity_key(fragment_raw),
            staff_profile=self.target_profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        match = InvigilationStaffNameMatch.objects.get(
            cycle=self.cycle,
            normalized_name=invigilator_identity_key(fragment_raw),
        )
        self.assertEqual(match.status, InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED)
        staff_alias_services.apply_saved_aliases_to_cycle(
            user=self.head, cycle=self.cycle, auto_apply=True
        )
        fragment_assignment.refresh_from_db()
        self.assertIsNone(fragment_assignment.staff_profile_id)


class StaffNameCorrectionReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_report_head")
        cls.staff = _create_staff_user("invig_report_staff", "Regular Staff")
        cls.role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.mapped_profile = StaffProfile.objects.create(
            user=User.objects.create_user(
                username="report.mapped",
                email="report.mapped@example.com",
                password="testpass123",
            ),
            name="Correct DB Name",
            email="report.mapped@example.com",
            role=cls.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        cls.cycle = InvigilationCycle.objects.create(
            title="Report cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.head,
            status=InvigilationCycle.STATUS_EXTRACTED,
        )
        PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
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
            course_code="EGCO4000",
            exam_index="M1",
            source_row_index=1,
        )
        cls.pdf_name = "Mr. PDF Raw Spelling"
        InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.pdf_name,
            staff_profile=cls.mapped_profile,
            match_status=InvigilationAssignment.MATCH_ALIAS_MATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        staff_matching_review_services.sync_staff_name_matches_for_cycle(cls.cycle)
        InvigilationStaffNameMatch.objects.filter(
            cycle=cls.cycle, raw_name=cls.pdf_name
        ).update(staff_profile=cls.mapped_profile)
        InvigilationStaffNameMatch.objects.create(
            cycle=cls.cycle,
            raw_name="DemoFragment",
            normalized_name=invigilator_identity_key("DemoFragment"),
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
            remarks="FRAGMENT_QUARANTINED: single-token surname fragment; raw preserved.",
        )
        InvigilationStaffNameMatch.objects.create(
            cycle=cls.cycle,
            raw_name="Mr. Needs Review Person",
            normalized_name=invigilator_identity_key("Mr. Needs Review Person"),
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
        )

    def test_report_includes_mapped_and_excludes_fragments_from_main_table(self):
        report = build_staff_name_correction_report(self.cycle)
        mapped_pdf_names = [row.pdf_name for row in report.mapped_rows]
        self.assertIn(self.pdf_name, mapped_pdf_names)
        mapped = next(row for row in report.mapped_rows if row.pdf_name == self.pdf_name)
        self.assertEqual(mapped.db_name, "Correct DB Name")
        self.assertEqual(mapped.email, "report.mapped@example.com")
        fragment_names = [row.pdf_name for row in report.suppressed_fragments]
        self.assertIn("DemoFragment", fragment_names)
        self.assertNotIn("DemoFragment", mapped_pdf_names)

    def test_report_csv_has_sections(self):
        csv_text = export_staff_name_correction_report_csv(self.cycle)
        self.assertIn("PDF Staff Name Correction Report", csv_text)
        self.assertIn("Mapped staff names", csv_text)
        self.assertIn("Suppressed parser fragments", csv_text)
        self.assertIn("Needs manual verification", csv_text)
        self.assertIn(self.pdf_name, csv_text)
        self.assertIn("Mr. Needs Review Person", csv_text)

    def test_head_can_download_report_staff_cannot(self):
        client = Client()
        url = reverse(
            "exams_invigilation:cycle_staff_name_correction_report",
            kwargs={"pk": self.cycle.pk},
        )
        client.force_login(self.head)
        resp = client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn(self.pdf_name, resp.content.decode())

        client.force_login(self.staff)
        resp = client.get(url)
        self.assertEqual(resp.status_code, 403)

    def test_operational_readiness_label_on_cycle_detail(self):
        client = Client()
        client.force_login(self.head)
        resp = client.get(reverse("exams_invigilation:cycle_detail", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "recognized")
        self.assertContains(resp, "Download staff-name correction report")
        self.assertContains(resp, "Needs review")


class OperationalReadinessLabelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_ops_ready_head")
        cls.role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.mapped_profile = StaffProfile.objects.create(
            user=User.objects.create_user(
                username="ops.ready.mapped",
                email="ops.ready.mapped@example.com",
                password="testpass123",
            ),
            name="Ready Mapped Person",
            email="ops.ready.mapped@example.com",
            role=cls.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )
        cls.cycle = InvigilationCycle.objects.create(
            title="Operational readiness cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.head,
            status=InvigilationCycle.STATUS_EXTRACTED,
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
        mapped_duty = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO4100",
            exam_index="M1",
            source_row_index=1,
        )
        fragment_duty = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO4101",
            exam_index="M2",
            source_row_index=2,
        )
        InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=mapped_duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw="Mr. Ready Mapped Person",
            staff_profile=cls.mapped_profile,
            match_status=InvigilationAssignment.MATCH_MATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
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
        InvigilationStaffNameAlias.objects.create(
            raw_name="Mr. UnrelatedProfile Variant",
            normalized_name=invigilator_identity_key("Mr. UnrelatedProfile Variant"),
            staff_profile=cls.mapped_profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_CONFLICTED,
        )

    def test_cancelled_fragment_and_conflicted_correction_do_not_block_readiness(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        readiness = staff_matching_review_services.compute_publish_readiness(self.cycle)
        self.assertGreaterEqual(readiness.fragments_suppressed_count, 1)
        self.assertGreaterEqual(readiness.conflicted_corrections_count, 1)
        self.assertEqual(readiness.operational_readiness_label, "Ready to publish")

        client = Client()
        client.force_login(self.head)
        resp = client.get(reverse("exams_invigilation:cycle_detail", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Ready to publish")
        self.assertNotContains(resp, "Needs review")


class FreshCycleSavedMappingReadinessTests(TestCase):
    """Fresh extraction + auto-apply readiness (INVIG-1X)."""

    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_fresh_ready_head")
        cls.role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.target_user = User.objects.create_user(
            username="fresh.ready.mapped",
            email="fresh.ready.mapped@example.com",
            password="testpass123",
        )
        cls.target_profile = StaffProfile.objects.create(
            user=cls.target_user,
            name="Fresh Mapped Invigilator",
            email="fresh.ready.mapped@example.com",
            role=cls.role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.cycle = InvigilationCycle.objects.create(
            title="Fresh Spring 2026 Final",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.head,
            status=InvigilationCycle.STATUS_EXTRACTED,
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
            course_code="EGCO6000",
            exam_index="M1",
            source_row_index=1,
        )
        cls.raw_name = "Mr. Fresh PDF Spelling Variant"
        cls.identity_key = invigilator_identity_key(cls.raw_name)
        cls.assignment = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.raw_name,
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        InvigilationStaffNameAlias.objects.create(
            raw_name=cls.raw_name,
            normalized_name=cls.identity_key,
            staff_profile=cls.target_profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )
        fragment_duty = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO6001",
            exam_index="M2",
            source_row_index=2,
        )
        cls.demo_fragment_assignment = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=fragment_duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw="DemoFragment",
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        InvigilationStaffNameAlias.objects.create(
            raw_name="Mr. Inactive Conflicted Name",
            normalized_name=invigilator_identity_key("Mr. Inactive Conflicted Name"),
            staff_profile=cls.target_profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_CONFLICTED,
        )

    def _run_fresh_extraction_flow(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        staff_alias_services.apply_saved_aliases_to_cycle(
            user=self.head,
            cycle=self.cycle,
            auto_apply=True,
        )
        suppress_fragment_draft_assignments_for_cycle(
            cycle=self.cycle,
            actor=self.head,
            audit=True,
        )

    def test_auto_apply_updates_match_row(self):
        self._run_fresh_extraction_flow()
        match = InvigilationStaffNameMatch.objects.get(
            cycle=self.cycle,
            normalized_name=self.identity_key,
        )
        self.assertEqual(match.staff_profile_id, self.target_profile.pk)
        self.assertEqual(match.auto_match_status, InvigilationAssignment.MATCH_ALIAS_MATCHED)

    def test_readiness_survives_recompute_after_auto_apply(self):
        self._run_fresh_extraction_flow()
        readiness = staff_matching_review_services.compute_publish_readiness(self.cycle)
        self.assertGreaterEqual(readiness.staff_recognized_count, 1)
        self.assertEqual(readiness.new_or_unresolved_count, 0)
        self.assertEqual(readiness.remaining_unresolved_count, 0)
        self.assertEqual(readiness.operational_readiness_label, "Ready to confirm extraction")

    def test_saved_correction_name_not_bulk_ready(self):
        self._run_fresh_extraction_flow()
        preview = staff_matching_review_services.build_bulk_high_confidence_preview(self.cycle)
        normalized_names = {row.normalized_name for row in preview}
        self.assertNotIn(self.identity_key, normalized_names)

    def test_fragment_and_conflicted_correction_do_not_block_readiness(self):
        self._run_fresh_extraction_flow()
        readiness = staff_matching_review_services.compute_publish_readiness(self.cycle)
        self.assertGreaterEqual(readiness.fragments_suppressed_count, 1)
        self.assertGreaterEqual(readiness.conflicted_corrections_count, 1)
        self.assertEqual(readiness.operational_readiness_label, "Ready to confirm extraction")

    def test_stale_match_rows_cleared_after_recompute(self):
        self._run_fresh_extraction_flow()
        from apps.exams_invigilation.services.saved_mapping_readiness import (
            build_saved_mapping_extraction_diagnostic,
        )

        diagnostic = build_saved_mapping_extraction_diagnostic(self.cycle)
        self.assertEqual(diagnostic.correction_applied_match_not_updated, 0)
        self.assertEqual(diagnostic.stale_unresolved_match_rows, 0)
        self.assertGreaterEqual(diagnostic.resolved_by_saved_correction, 1)

    def test_fragment_assignment_cancelled_after_extraction_flow(self):
        self._run_fresh_extraction_flow()
        self.demo_fragment_assignment.refresh_from_db()
        self.assertEqual(self.demo_fragment_assignment.status, InvigilationAssignment.STATUS_CANCELLED)
        self.assertEqual(self.demo_fragment_assignment.staff_name_raw, "DemoFragment")
        self.assertIsNone(self.demo_fragment_assignment.staff_profile_id)
        self.assertEqual(self.demo_fragment_assignment.match_status, InvigilationAssignment.MATCH_UNMATCHED)
        match = InvigilationStaffNameMatch.objects.filter(
            cycle=self.cycle,
            raw_name="DemoFragment",
            status=InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
        ).first()
        self.assertIsNotNone(match)
        self.assertIn("FRAGMENT_QUARANTINED", match.remarks or "")
        self.assertTrue(
            AuditLog.objects.filter(action="INVIGILATION_FRAGMENT_ASSIGNMENT_SUPPRESSED").exists()
        )

    def test_publish_does_not_activate_fragment_assignments(self):
        self._run_fresh_extraction_flow()
        self.cycle.extraction_confirmed_at = timezone.now()
        self.cycle.save(update_fields=["extraction_confirmed_at"])
        ok, message = publish_cycle(user=self.head, cycle=self.cycle, staff_warning_count=0)
        self.assertTrue(ok, message)
        self.demo_fragment_assignment.refresh_from_db()
        self.assertEqual(self.demo_fragment_assignment.status, InvigilationAssignment.STATUS_CANCELLED)
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.status, InvigilationAssignment.STATUS_ACTIVE)
