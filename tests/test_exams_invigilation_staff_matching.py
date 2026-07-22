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
from apps.exams_invigilation.services import (
    cycle_services,
    publish_services,
    query_services,
    staff_alias_services,
    staff_matching_review_services,
)
from apps.exams_invigilation.services.staff_matching import (
    invigilator_identity_key,
    normalize_invigilator_name,
    search_staff_profiles,
    suggest_staff_candidates,
)
from apps.exams_invigilation.services.staff_name_safety import is_unsafe_token_only_match
from apps.exams_invigilation.services.staff_name_variants import (
    equivalent_variant_map,
    refresh_pending_normalized_names,
)
from apps.workflows.models import AuditLog
from tests.test_exams_invigilation_permissions import SHARED_BRANCH, SHARED_UNIT, _create_ac_head_user, _create_staff_user

User = get_user_model()


class InvigilationStaffMatchingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ac_head = _create_ac_head_user("invig_staff_match_head")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.target_user = User.objects.create_user(
            username="invig_target_staff",
            email="invig_target_staff@example.com",
            password="testpass123",
        )
        cls.target_profile = StaffProfile.objects.create(
            user=cls.target_user,
            name="Mr. Target Invigilator Person",
            email="invig_target_staff@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.other_staff = _create_staff_user("invig_staff_other", "Other Staff")
        cls.cycle = InvigilationCycle.objects.create(
            title="Staff Match Cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.ac_head,
            status=InvigilationCycle.STATUS_NEEDS_REVIEW,
            extraction_confirmed_at=timezone.now(),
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
        cls.duty = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO3120",
            course_title="Networks",
            room_number="B204",
            exam_index="M1",
            source_row_index=0,
        )
        cls.raw_name = "Mr. Target Invigilator Persn"
        cls.normalized = normalize_invigilator_name(cls.raw_name)
        cls.assignment = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=cls.duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.raw_name,
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )

    def test_staff_matching_review_requires_manage_permission(self):
        client = Client()
        client.force_login(self.other_staff)
        resp = client.get(reverse("exams_invigilation:staff_matching_review", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_staff_matching_review_loads_for_head(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:staff_matching_review", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.raw_name)
        self.assertContains(resp, "Staff matching review")

    def test_suggest_staff_candidates_finds_close_match(self):
        candidates = suggest_staff_candidates(self.raw_name, cycle=self.cycle)
        profile_ids = {c.profile_id for c in candidates}
        self.assertIn(self.target_profile.pk, profile_ids)

    def test_confirm_match_updates_assignment_and_preserves_raw_name(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        ok, message = staff_matching_review_services.confirm_staff_name_match(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_name=self.normalized,
            staff_profile_id=self.target_profile.pk,
            remarks="Typo in PDF",
        )
        self.assertTrue(ok, message)
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.staff_profile_id, self.target_profile.pk)
        self.assertEqual(self.assignment.staff_name_raw, self.raw_name)
        self.assertEqual(self.assignment.match_status, InvigilationAssignment.MATCH_CONFIRMED)
        audit = AuditLog.objects.filter(action="INVIGILATION_STAFF_MATCH_CONFIRMED").first()
        self.assertIsNotNone(audit)

    def test_my_duties_shows_assignment_after_manual_match_and_publish(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        staff_matching_review_services.confirm_staff_name_match(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_name=self.normalized,
            staff_profile_id=self.target_profile.pk,
        )
        self.assignment.status = InvigilationAssignment.STATUS_ACTIVE
        self.assignment.save(update_fields=["status"])
        self.cycle.status = InvigilationCycle.STATUS_PUBLISHED
        self.cycle.save(update_fields=["status"])

        assignments = list(query_services.my_invigilation_assignments(self.target_user, cycle=self.cycle))
        self.assertEqual(len(assignments), 1)
        self.assertEqual(assignments[0].staff_name_raw, self.raw_name)

        client = Client()
        client.force_login(self.target_user)
        resp = client.get(reverse("exams_invigilation:my_duties"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "EGCO3120")
        self.assertNotContains(resp, "No matched invigilation duties")

    def test_unmatched_staff_does_not_block_publish(self):
        readiness = staff_matching_review_services.compute_publish_readiness(self.cycle)
        self.assertEqual(readiness.blocking_issue_count, 0)
        self.assertGreater(readiness.unmatched_count, 0)
        self.assertTrue(readiness.technically_publishable)

        self.cycle.extraction_confirmed_at = self.cycle.created_at
        self.cycle.save(update_fields=["extraction_confirmed_at"])
        self.assignment.staff_profile = self.target_profile
        self.assignment.match_status = InvigilationAssignment.MATCH_MATCHED
        self.assignment.save()
        ok, message = publish_services.publish_cycle(user=self.ac_head, cycle=self.cycle, staff_warning_count=0)
        self.assertTrue(ok, message)

    def test_publish_warning_context_when_unmatched_remain(self):
        readiness = staff_matching_review_services.compute_publish_readiness(self.cycle)
        self.assertIn("My Invigilation Duties", readiness.publish_warning)
        self.assertEqual(readiness.readiness_label, "Needs staff matching review")

    def test_leave_unresolved_creates_audit_entry(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        ok, message = staff_matching_review_services.leave_staff_name_unresolved(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_name=self.normalized,
            remarks="External invigilator not in roster",
        )
        self.assertTrue(ok, message)
        record = InvigilationStaffNameMatch.objects.get(cycle=self.cycle, normalized_name=self.normalized)
        self.assertEqual(record.status, InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED)
        self.assertTrue(AuditLog.objects.filter(action="INVIGILATION_STAFF_MATCH_LEFT_UNRESOLVED").exists())

    def test_cycle_detail_shows_publish_readiness(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:cycle_detail", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Needs review")

    def test_my_duties_empty_state_message(self):
        client = Client()
        client.force_login(self.other_staff)
        resp = client.get(reverse("exams_invigilation:my_duties"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "No matched invigilation duties were found for your profile in published cycles.")


class InvigilationBulkStaffMatchingTests(TestCase):
    """Bulk high-confidence confirmation (INVIG-1M)."""

    @classmethod
    def setUpTestData(cls):
        cls.ac_head = _create_ac_head_user("invig_bulk_head")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.target_user = User.objects.create_user(
            username="invig_bulk_target",
            email="invig_bulk_target@example.com",
            password="testpass123",
        )
        cls.target_profile = StaffProfile.objects.create(
            user=cls.target_user,
            name="Mr. Target Invigilator Person",
            email="invig_bulk_target@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.other_staff = _create_staff_user("invig_bulk_other", "Other Staff")
        cls.cycle = InvigilationCycle.objects.create(
            title="Bulk Match Cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.ac_head,
            status=InvigilationCycle.STATUS_NEEDS_REVIEW,
        )
        cls.extraction_run = PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
            blocking_issue_count=0,
        )
        session = ExamSession.objects.create(
            cycle=cls.cycle,
            exam_day="Tuesday",
            exam_date=date(2026, 6, 2),
            start_time=time(10, 0),
            sort_key="2026-06-02T10:00",
        )
        duty = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO3130",
            course_title="Embedded",
            room_number="B205",
            exam_index="M2",
            source_row_index=0,
        )
        cls.high_conf_raw = "Mr. Target Invigilator Pers"
        cls.high_conf_normalized = normalize_invigilator_name(cls.high_conf_raw)
        cls.high_conf_assignment = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.high_conf_raw,
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        duty2 = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO3140",
            course_title="Low Match Course",
            room_number="B206",
            exam_index="M3",
            source_row_index=1,
        )
        cls.low_conf_raw = "Xyz Unknown Person"
        cls.low_conf_normalized = normalize_invigilator_name(cls.low_conf_raw)
        InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty2,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.low_conf_raw,
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )

    def test_high_confidence_candidate_in_bulk_preview(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        preview = staff_matching_review_services.build_bulk_high_confidence_preview(self.cycle)
        keys = {row.normalized_name for row in preview}
        self.assertIn(self.high_conf_normalized, keys)

    def test_low_score_candidate_excluded_from_bulk_preview(self):
        preview = staff_matching_review_services.build_bulk_high_confidence_preview(self.cycle)
        keys = {row.normalized_name for row in preview}
        self.assertNotIn(self.low_conf_normalized, keys)

    def test_ambiguous_candidate_excluded_from_bulk_preview(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        InvigilationStaffNameMatch.objects.filter(
            cycle=self.cycle,
            normalized_name=self.high_conf_normalized,
        ).update(status=InvigilationStaffNameMatch.STATUS_AMBIGUOUS, auto_match_status="AMBIGUOUS")
        preview = staff_matching_review_services.build_bulk_high_confidence_preview(self.cycle)
        keys = {row.normalized_name for row in preview}
        self.assertNotIn(self.high_conf_normalized, keys)

    def test_left_unresolved_excluded_from_bulk_preview(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        staff_matching_review_services.leave_staff_name_unresolved(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_name=self.high_conf_normalized,
            remarks="Needs manual check",
        )
        preview = staff_matching_review_services.build_bulk_high_confidence_preview(self.cycle)
        keys = {row.normalized_name for row in preview}
        self.assertNotIn(self.high_conf_normalized, keys)

    def test_bulk_confirm_updates_assignments_preserves_raw_name(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        result = staff_matching_review_services.bulk_confirm_staff_matches(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_names=[self.high_conf_normalized],
        )
        self.assertEqual(result.confirmed_count, 1)
        self.high_conf_assignment.refresh_from_db()
        self.assertEqual(self.high_conf_assignment.staff_profile_id, self.target_profile.pk)
        self.assertEqual(self.high_conf_assignment.staff_name_raw, self.high_conf_raw)
        self.assertEqual(self.high_conf_assignment.match_status, InvigilationAssignment.MATCH_CONFIRMED)

    def test_bulk_confirm_creates_audit_entry(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        staff_matching_review_services.bulk_confirm_staff_matches(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_names=[self.high_conf_normalized],
        )
        audit = AuditLog.objects.filter(action="INVIGILATION_STAFF_MATCH_BULK_CONFIRMED").first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.after.get("confirmed_count"), 1)

    def test_bulk_confirm_permission_gate(self):
        client = Client()
        client.force_login(self.other_staff)
        resp = client.post(
            reverse("exams_invigilation:staff_matching_bulk_confirm", kwargs={"pk": self.cycle.pk}),
            {"normalized_names": [self.high_conf_normalized]},
        )
        self.assertEqual(resp.status_code, 403)

    def test_my_duties_after_bulk_confirm_and_publish(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        staff_matching_review_services.bulk_confirm_staff_matches(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_names=[self.high_conf_normalized],
        )
        self.high_conf_assignment.status = InvigilationAssignment.STATUS_ACTIVE
        self.high_conf_assignment.save(update_fields=["status"])
        self.cycle.status = InvigilationCycle.STATUS_PUBLISHED
        self.cycle.save(update_fields=["status"])

        assignments = list(query_services.my_invigilation_assignments(self.target_user, cycle=self.cycle))
        self.assertEqual(len(assignments), 1)
        self.assertEqual(assignments[0].staff_name_raw, self.high_conf_raw)

    def test_bulk_preview_section_on_review_page(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:staff_matching_review", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "High-confidence matches ready for bulk confirmation")
        self.assertContains(resp, "Confirm selected high-confidence matches")


class InvigilationStaffAliasTests(TestCase):
    """Reusable staff aliases and draft cycle discard (INVIG-1N)."""

    @classmethod
    def setUpTestData(cls):
        cls.ac_head = _create_ac_head_user("invig_alias_head")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.target_user = User.objects.create_user(
            username="invig_alias_target",
            email="invig_alias_target@example.com",
            password="testpass123",
        )
        cls.target_profile = StaffProfile.objects.create(
            user=cls.target_user,
            name="Mr. Target Invigilator Person",
            email="invig_alias_target@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.other_user = User.objects.create_user(
            username="invig_alias_other_profile",
            email="invig_alias_other_profile@example.com",
            password="testpass123",
        )
        cls.other_profile = StaffProfile.objects.create(
            user=cls.other_user,
            name="Mr. Other Invigilator Person",
            email="invig_alias_other_profile@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.other_staff = _create_staff_user("invig_alias_other", "Other Staff")
        cls.cycle = InvigilationCycle.objects.create(
            title="Alias Match Cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.ac_head,
            status=InvigilationCycle.STATUS_NEEDS_REVIEW,
            extraction_confirmed_at=timezone.now(),
        )
        cls.extraction_run = PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
            blocking_issue_count=0,
        )
        session = ExamSession.objects.create(
            cycle=cls.cycle,
            exam_day="Wednesday",
            exam_date=date(2026, 6, 3),
            start_time=time(11, 0),
            sort_key="2026-06-03T11:00",
        )
        cls.duty = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO3150",
            course_title="Alias Course",
            room_number="B207",
            exam_index="M4",
            source_row_index=0,
        )
        cls.raw_name = "Mr. Target Invigilator Pers"
        cls.normalized = normalize_invigilator_name(cls.raw_name)
        cls.assignment = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=cls.duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.raw_name,
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )

    def test_alias_created_when_save_for_future_checked(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        ok, _ = staff_matching_review_services.confirm_staff_name_match(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_name=self.normalized,
            staff_profile_id=self.target_profile.pk,
            save_for_future=True,
        )
        self.assertTrue(ok)
        alias = InvigilationStaffNameAlias.objects.get(
            normalized_name=self.normalized,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )
        self.assertEqual(alias.staff_profile_id, self.target_profile.pk)
        self.assertEqual(alias.raw_name, self.raw_name)
        self.assertTrue(AuditLog.objects.filter(action="INVIGILATION_STAFF_ALIAS_CREATED").exists())

    def test_alias_not_created_without_save_for_future(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        staff_matching_review_services.confirm_staff_name_match(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_name=self.normalized,
            staff_profile_id=self.target_profile.pk,
            save_for_future=False,
        )
        self.assertFalse(InvigilationStaffNameAlias.objects.filter(normalized_name=self.normalized).exists())

    def test_bulk_confirmation_can_create_aliases(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        preview = staff_matching_review_services.build_bulk_high_confidence_preview(self.cycle)
        self.assertIn(self.normalized, {row.normalized_name for row in preview})
        result = staff_matching_review_services.bulk_confirm_staff_matches(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_names=[self.normalized],
            save_aliases=True,
            save_alias_names=[self.normalized],
        )
        self.assertEqual(result.confirmed_count, 1)
        alias = InvigilationStaffNameAlias.objects.get(
            normalized_name=self.normalized,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )
        self.assertEqual(alias.source, InvigilationStaffNameAlias.SOURCE_BULK_CONFIRMATION)

    def test_future_extraction_applies_existing_alias(self):
        staff_alias_services.create_or_update_alias(
            user=self.ac_head,
            cycle=self.cycle,
            raw_name=self.raw_name,
            staff_profile=self.target_profile,
            source=InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
        )
        self.assignment.staff_profile = None
        self.assignment.match_status = InvigilationAssignment.MATCH_UNMATCHED
        self.assignment.save()
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        result = staff_alias_services.apply_saved_aliases_to_cycle(user=self.ac_head, cycle=self.cycle)
        self.assertEqual(result.assignment_updates, 1)
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.staff_profile_id, self.target_profile.pk)
        self.assertEqual(self.assignment.match_status, InvigilationAssignment.MATCH_ALIAS_MATCHED)
        self.assertEqual(self.assignment.staff_name_raw, self.raw_name)

    def test_disabled_alias_is_ignored(self):
        alias = staff_alias_services.create_or_update_alias(
            user=self.ac_head,
            cycle=self.cycle,
            raw_name=self.raw_name,
            staff_profile=self.target_profile,
            source=InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
        )
        staff_alias_services.disable_alias(user=self.ac_head, alias=alias)
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        result = staff_alias_services.apply_saved_aliases_to_cycle(user=self.ac_head, cycle=self.cycle)
        self.assertEqual(result.assignment_updates, 0)
        self.assignment.refresh_from_db()
        self.assertIsNone(self.assignment.staff_profile_id)

    def test_conflicting_aliases_mark_prior_as_conflicted(self):
        staff_alias_services.create_or_update_alias(
            user=self.ac_head,
            cycle=self.cycle,
            raw_name=self.raw_name,
            staff_profile=self.target_profile,
            source=InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
        )
        staff_alias_services.create_or_update_alias(
            user=self.ac_head,
            cycle=self.cycle,
            raw_name=self.raw_name,
            staff_profile=self.other_profile,
            source=InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
        )
        self.assertEqual(
            InvigilationStaffNameAlias.objects.filter(
                normalized_name=self.normalized,
                status=InvigilationStaffNameAlias.STATUS_CONFLICTED,
            ).count(),
            1,
        )
        readiness = staff_matching_review_services.compute_publish_readiness(self.cycle)
        self.assertEqual(readiness.conflicted_alias_count, 1)

    def test_apply_saved_aliases_audit_entry(self):
        staff_alias_services.create_or_update_alias(
            user=self.ac_head,
            cycle=self.cycle,
            raw_name=self.raw_name,
            staff_profile=self.target_profile,
            source=InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
        )
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        staff_alias_services.apply_saved_aliases_to_cycle(user=self.ac_head, cycle=self.cycle)
        audit = AuditLog.objects.filter(action="INVIGILATION_STAFF_ALIAS_APPLIED_TO_CYCLE").first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.after.get("assignment_updates"), 1)

    def test_alias_survives_draft_cycle_discard(self):
        alias = staff_alias_services.create_or_update_alias(
            user=self.ac_head,
            cycle=self.cycle,
            raw_name=self.raw_name,
            staff_profile=self.target_profile,
            source=InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
        )
        alias_id = alias.pk
        ok, message = cycle_services.discard_draft_cycle(user=self.ac_head, cycle=self.cycle)
        self.assertTrue(ok, message)
        self.assertTrue(InvigilationStaffNameAlias.objects.filter(pk=alias_id).exists())
        self.assertFalse(InvigilationAssignment.objects.filter(cycle=self.cycle).exists())
        self.assertTrue(AuditLog.objects.filter(action="INVIGILATION_CYCLE_DISCARDED").exists())

    def test_published_cycle_cannot_be_discarded(self):
        self.cycle.status = InvigilationCycle.STATUS_PUBLISHED
        self.cycle.save(update_fields=["status"])
        ok, message = cycle_services.discard_draft_cycle(user=self.ac_head, cycle=self.cycle)
        self.assertFalse(ok)
        self.assertIn("discarded", message.lower())

    def test_draft_extracted_cycle_can_be_discarded_by_head(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:cycle_discard_confirm", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 200)
        resp = client.post(reverse("exams_invigilation:cycle_discard", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 302)
        self.cycle.refresh_from_db()
        self.assertIn(self.cycle.status, {InvigilationCycle.STATUS_DRAFT, InvigilationCycle.STATUS_UPLOADED})

    def test_ordinary_staff_cannot_manage_aliases_or_discard(self):
        client = Client()
        client.force_login(self.other_staff)
        resp = client.post(reverse("exams_invigilation:staff_matching_apply_aliases", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 403)
        resp = client.post(reverse("exams_invigilation:cycle_discard", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_my_duties_shows_alias_matched_assignment_after_publish(self):
        staff_alias_services.create_or_update_alias(
            user=self.ac_head,
            cycle=self.cycle,
            raw_name=self.raw_name,
            staff_profile=self.target_profile,
            source=InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
        )
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        staff_alias_services.apply_saved_aliases_to_cycle(user=self.ac_head, cycle=self.cycle)
        self.assignment.refresh_from_db()
        self.assignment.status = InvigilationAssignment.STATUS_ACTIVE
        self.assignment.save(update_fields=["status"])
        self.cycle.status = InvigilationCycle.STATUS_PUBLISHED
        self.cycle.save(update_fields=["status"])

        assignments = list(query_services.my_invigilation_assignments(self.target_user, cycle=self.cycle))
        self.assertEqual(len(assignments), 1)
        client = Client()
        client.force_login(self.target_user)
        resp = client.get(reverse("exams_invigilation:my_duties"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "EGCO3150")

    def test_manual_confirm_view_save_alias_checkbox(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        client = Client()
        client.force_login(self.ac_head)
        resp = client.post(
            reverse("exams_invigilation:staff_matching_confirm", kwargs={"pk": self.cycle.pk}),
            {
                "normalized_name": self.normalized,
                "staff_profile_id": self.target_profile.pk,
                "save_for_future": "on",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(
            InvigilationStaffNameAlias.objects.filter(
                normalized_name=self.normalized,
                status=InvigilationStaffNameAlias.STATUS_ACTIVE,
            ).exists()
        )

    def test_publish_readiness_includes_alias_counts(self):
        staff_alias_services.create_or_update_alias(
            user=self.ac_head,
            cycle=self.cycle,
            raw_name=self.raw_name,
            staff_profile=self.target_profile,
            source=InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
        )
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        staff_alias_services.apply_saved_aliases_to_cycle(user=self.ac_head, cycle=self.cycle)
        readiness = staff_matching_review_services.compute_publish_readiness(self.cycle)
        self.assertEqual(readiness.alias_matched_count, 1)


class InvigilationStaffAliasManagementTests(TestCase):
    """Alias management UI and readiness drill-down (INVIG-1O)."""

    @classmethod
    def setUpTestData(cls):
        cls.ac_head = _create_ac_head_user("invig_alias_mgmt_head")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.target_user = User.objects.create_user(
            username="invig_alias_mgmt_target",
            email="invig_alias_mgmt_target@example.com",
            password="testpass123",
        )
        cls.target_profile = StaffProfile.objects.create(
            user=cls.target_user,
            name="Mr. Target Invigilator Person",
            email="invig_alias_mgmt_target@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.other_staff = _create_staff_user("invig_alias_mgmt_other", "Other Staff")
        cls.cycle = InvigilationCycle.objects.create(
            title="Alias Mgmt Cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.ac_head,
            status=InvigilationCycle.STATUS_NEEDS_REVIEW,
            extraction_confirmed_at=timezone.now(),
        )
        PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
            blocking_issue_count=0,
        )
        cls.raw_name = "Mr. Target Invigilator Pers"
        cls.normalized = normalize_invigilator_name(cls.raw_name)
        cls.alias = staff_alias_services.create_or_update_alias(
            user=cls.ac_head,
            cycle=cls.cycle,
            raw_name=cls.raw_name,
            staff_profile=cls.target_profile,
            source=InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
        )

    def test_alias_management_page_requires_head(self):
        client = Client()
        client.force_login(self.other_staff)
        resp = client.get(reverse("exams_invigilation:staff_alias_list"))
        self.assertEqual(resp.status_code, 403)

    def test_head_can_view_alias_management_page(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:staff_alias_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Saved staff-name corrections")
        self.assertContains(resp, self.raw_name)
        self.assertContains(resp, self.target_profile.name)

    def test_head_can_disable_alias(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.post(
            reverse("exams_invigilation:staff_alias_disable", kwargs={"pk": self.alias.pk}),
            {"notes": "No longer needed"},
        )
        self.assertEqual(resp.status_code, 302)
        self.alias.refresh_from_db()
        self.assertEqual(self.alias.status, InvigilationStaffNameAlias.STATUS_DISABLED)
        self.assertTrue(AuditLog.objects.filter(action="INVIGILATION_STAFF_ALIAS_DISABLED").exists())

    def test_disabled_alias_ignored_by_apply(self):
        staff_alias_services.disable_alias(user=self.ac_head, alias=self.alias)
        session = ExamSession.objects.create(
            cycle=self.cycle,
            exam_day="Thursday",
            exam_date=date(2026, 6, 4),
            start_time=time(12, 0),
            sort_key="2026-06-04T12:00",
        )
        duty = ExamDuty.objects.create(
            cycle=self.cycle,
            session=session,
            course_code="EGCO3160",
            course_title="Mgmt Course",
            room_number="B208",
            exam_index="M5",
            source_row_index=0,
        )
        InvigilationAssignment.objects.create(
            cycle=self.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=self.raw_name,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        result = staff_alias_services.apply_saved_aliases_to_cycle(user=self.ac_head, cycle=self.cycle)
        self.assertEqual(result.aliases_applied, 0)

    def test_alias_can_be_reenabled_when_safe(self):
        staff_alias_services.disable_alias(user=self.ac_head, alias=self.alias)
        ok, message = staff_alias_services.enable_alias(user=self.ac_head, alias=self.alias)
        self.assertTrue(ok, message)
        self.alias.refresh_from_db()
        self.assertEqual(self.alias.status, InvigilationStaffNameAlias.STATUS_ACTIVE)
        self.assertTrue(AuditLog.objects.filter(action="INVIGILATION_STAFF_ALIAS_REENABLED").exists())

    def test_alias_reenable_blocked_when_active_conflict(self):
        staff_alias_services.disable_alias(user=self.ac_head, alias=self.alias)
        staff_alias_services.create_or_update_alias(
            user=self.ac_head,
            cycle=self.cycle,
            raw_name=self.raw_name,
            staff_profile=self.target_profile,
            source=InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
        )
        ok, message = staff_alias_services.enable_alias(user=self.ac_head, alias=self.alias)
        self.assertFalse(ok)
        self.assertIn("active alias", message.lower())

    def test_readiness_panel_includes_alias_counts(self):
        session = ExamSession.objects.create(
            cycle=self.cycle,
            exam_day="Friday",
            exam_date=date(2026, 6, 5),
            start_time=time(13, 0),
            sort_key="2026-06-05T13:00",
        )
        duty = ExamDuty.objects.create(
            cycle=self.cycle,
            session=session,
            course_code="EGCO3170",
            course_title="Readiness Course",
            room_number="B209",
            exam_index="M6",
            source_row_index=0,
        )
        InvigilationAssignment.objects.create(
            cycle=self.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=self.raw_name,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        staff_alias_services.apply_saved_aliases_to_cycle(user=self.ac_head, cycle=self.cycle)
        readiness = staff_matching_review_services.compute_publish_readiness(self.cycle)
        self.assertGreaterEqual(readiness.unique_raw_names_count, 1)
        self.assertGreaterEqual(readiness.aliases_available_count, 1)
        self.assertGreaterEqual(readiness.aliases_applied_to_cycle_count, 1)
        self.assertGreaterEqual(readiness.bulk_ready_count, 0)

    def test_first_cycle_setup_guidance_on_review_page(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:staff_matching_review", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Staff name matching setup")
        self.assertContains(resp, "discard extracted data")

    def test_discard_wording_and_preserves_aliases(self):
        alias_id = self.alias.pk
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:cycle_discard_confirm", kwargs={"pk": self.cycle.pk}))
        self.assertContains(resp, "Discard extracted data")
        self.assertContains(resp, "Saved staff-name corrections will remain")
        resp = client.post(reverse("exams_invigilation:cycle_discard", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(InvigilationStaffNameAlias.objects.filter(pk=alias_id).exists())

    def test_apply_aliases_shows_result_summary(self):
        session = ExamSession.objects.create(
            cycle=self.cycle,
            exam_day="Saturday",
            exam_date=date(2026, 6, 6),
            start_time=time(14, 0),
            sort_key="2026-06-06T14:00",
        )
        duty = ExamDuty.objects.create(
            cycle=self.cycle,
            session=session,
            course_code="EGCO3180",
            course_title="Apply Result Course",
            room_number="B210",
            exam_index="M7",
            source_row_index=0,
        )
        InvigilationAssignment.objects.create(
            cycle=self.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=self.raw_name,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        client = Client()
        client.force_login(self.ac_head)
        resp = client.post(reverse("exams_invigilation:staff_matching_apply_aliases", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 302)
        resp = client.get(reverse("exams_invigilation:staff_matching_review", kwargs={"pk": self.cycle.pk}))
        self.assertContains(resp, "Re-apply saved corrections — result")
        self.assertContains(resp, "Names scanned")
        self.assertContains(resp, "Corrections applied")

    def test_update_alias_notes_creates_audit(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.post(
            reverse("exams_invigilation:staff_alias_update_notes", kwargs={"pk": self.alias.pk}),
            {"notes": "Calibration cycle note"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(AuditLog.objects.filter(action="INVIGILATION_STAFF_ALIAS_NOTES_UPDATED").exists())


class InvigilationManualProfileSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ac_head = _create_ac_head_user("invig_manual_search_head")
        cls.other_staff = _create_staff_user("invig_manual_search_other", "Other Staff")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})

        cls.toubi_user = User.objects.create_user(
            username="demo.variant.roubi",
            email="demo.variant.roubi@example.com",
            password="testpass123",
        )
        cls.toubi_profile = StaffProfile.objects.create(
            user=cls.toubi_user,
            name="Demo Kora Roubi",
            email="demo.variant.roubi@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )

        cls.hidden_user = User.objects.create_user(
            username="hidden.invig.profile",
            email="hidden.invig.profile@example.com",
            password="testpass123",
        )
        cls.hidden_profile = StaffProfile.objects.create(
            user=cls.hidden_user,
            name="Zedora Qx Hiddenmatch",
            email="hidden.invig.profile@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )

        cls.cycle = InvigilationCycle.objects.create(
            title="Manual Search Cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.ac_head,
            status=InvigilationCycle.STATUS_NEEDS_REVIEW,
            extraction_confirmed_at=timezone.now(),
        )
        PdfExtractionRun.objects.create(
            cycle=cls.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
            blocking_issue_count=0,
        )
        cls.raw_name = "Mr. Demo Kora Roobi"
        cls.normalized = normalize_invigilator_name(cls.raw_name)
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
            course_code="EGCO3100",
            course_title="Manual Search",
            room_number="B201",
            exam_index="MS1",
            source_row_index=0,
        )
        InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.raw_name,
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )

    def test_roobi_roubi_variant_improves_candidate_search(self):
        candidates = suggest_staff_candidates(self.raw_name, cycle=self.cycle, limit=10)
        profile_ids = {candidate.profile_id for candidate in candidates}
        self.assertIn(self.toubi_profile.pk, profile_ids)

    def test_manual_search_finds_profile_not_in_top_suggestions(self):
        unrelated_raw = "Completely Different Pdf Label"
        candidates = suggest_staff_candidates(unrelated_raw, cycle=self.cycle, limit=5)
        self.assertNotIn(self.hidden_profile.pk, {c.profile_id for c in candidates})
        search_hits = search_staff_profiles("hidden.invig.profile@example.com", cycle=self.cycle)
        self.assertTrue(any(hit.profile_id == self.hidden_profile.pk for hit in search_hits))

    def test_confirm_searched_profile_updates_assignment_and_audit(self):
        session = ExamSession.objects.create(
            cycle=self.cycle,
            exam_day="Tuesday",
            exam_date=date(2026, 6, 2),
            start_time=time(11, 0),
            sort_key="2026-06-02T11:00",
        )
        duty = ExamDuty.objects.create(
            cycle=self.cycle,
            session=session,
            course_code="EGCO3999",
            course_title="Hidden Search",
            room_number="B299",
            exam_index="H1",
            source_row_index=0,
        )
        assignment = InvigilationAssignment.objects.create(
            cycle=self.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw="Completely Different Pdf Label",
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        normalized = normalize_invigilator_name(assignment.staff_name_raw)
        ok, message = staff_matching_review_services.confirm_staff_name_match(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_name=normalized,
            staff_profile_id=self.hidden_profile.pk,
            via_profile_search=True,
            save_for_future=True,
        )
        self.assertTrue(ok, message)
        assignment.refresh_from_db()
        self.assertEqual(assignment.staff_profile_id, self.hidden_profile.pk)
        self.assertEqual(assignment.staff_name_raw, "Completely Different Pdf Label")
        self.assertTrue(
            AuditLog.objects.filter(action="INVIGILATION_MANUAL_PROFILE_SEARCH_MATCH_CONFIRMED").exists()
        )
        self.assertTrue(
            InvigilationStaffNameAlias.objects.filter(
                raw_name=assignment.staff_name_raw,
                staff_profile=self.hidden_profile,
            ).exists()
        )

    def test_ordinary_staff_cannot_confirm_manual_search(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        client = Client()
        client.force_login(self.other_staff)
        resp = client.post(
            reverse("exams_invigilation:staff_matching_confirm", kwargs={"pk": self.cycle.pk}),
            {
                "normalized_name": self.normalized,
                "staff_profile_id": self.toubi_profile.pk,
                "via_profile_search": "1",
            },
        )
        self.assertEqual(resp.status_code, 403)

    def test_staff_matching_review_shows_search_field(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:staff_matching_review", kwargs={"pk": self.cycle.pk}))
        self.assertContains(resp, "Search staff profile")


class InvigilationWrongMatchCorrectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_wrong_match_head")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.wrong_user = User.objects.create_user(
            username="demo.cleanup.unrelated",
            email="demo.cleanup.unrelated@example.com",
            password="testpass123",
        )
        cls.wrong_profile = StaffProfile.objects.create(
            user=cls.wrong_user,
            name="Demo Korian Vela Betara",
            email="demo.cleanup.unrelated@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.cycle = InvigilationCycle.objects.create(
            title="Wrong Match Cycle",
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
            course_code="EGCO3300",
            course_title="Wrong Match",
            room_number="B330",
            exam_index="W1",
            source_row_index=0,
        )
        cls.raw_name = "Mr. Demo Korian Vela Alphara"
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

    def test_demo_cleanup_cannot_confirm_to_unrelated_profile(self):
        ok, message = staff_matching_review_services.confirm_staff_name_match(
            user=self.head,
            cycle=self.cycle,
            normalized_name=self.normalized,
            staff_profile_id=self.wrong_profile.pk,
        )
        self.assertFalse(ok)
        self.assertIn("surname anchor", message.casefold())

    def test_demo_cleanup_not_bulk_eligible_to_unrelated_profile(self):
        preview = staff_matching_review_services.build_bulk_high_confidence_preview(self.cycle)
        self.assertFalse(any(row.normalized_name == self.normalized for row in preview))

    def test_correct_wrong_match_reverts_assignment_and_alias(self):
        InvigilationStaffNameMatch.objects.filter(cycle=self.cycle, normalized_name=self.normalized).update(
            status=InvigilationStaffNameMatch.STATUS_CONFIRMED,
            staff_profile=self.wrong_profile,
            confirmed_by=self.head,
            confirmed_at=timezone.now(),
        )
        self.assignment.staff_profile = self.wrong_profile
        self.assignment.match_status = InvigilationAssignment.MATCH_CONFIRMED
        self.assignment.save(update_fields=["staff_profile", "match_status"])
        InvigilationStaffNameAlias.objects.create(
            raw_name=self.raw_name,
            normalized_name=self.normalized,
            staff_profile=self.wrong_profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            source=InvigilationStaffNameAlias.SOURCE_MANUAL_CONFIRMATION,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )

        result = staff_matching_review_services.correct_incorrect_staff_match(
            user=self.head,
            cycle=self.cycle,
            raw_name=self.raw_name,
            remarks="Disabled: incorrect token-only match. DemoCleanup is not UnrelatedProfile.",
        )
        self.assertTrue(result.success)
        self.assertEqual(result.assignment_updates, 1)
        self.assertEqual(result.aliases_disabled, 1)

        self.assignment.refresh_from_db()
        self.assertIsNone(self.assignment.staff_profile_id)
        self.assertEqual(self.assignment.staff_name_raw, self.raw_name)
        self.assertEqual(self.assignment.match_status, InvigilationAssignment.MATCH_UNMATCHED)

        match = InvigilationStaffNameMatch.objects.get(cycle=self.cycle, normalized_name=self.normalized)
        self.assertEqual(match.status, InvigilationStaffNameMatch.STATUS_PENDING)
        self.assertIsNone(match.staff_profile_id)

        alias = InvigilationStaffNameAlias.objects.get(
            normalized_name=self.normalized,
            staff_profile=self.wrong_profile,
        )
        self.assertEqual(alias.status, InvigilationStaffNameAlias.STATUS_CONFLICTED)
        self.assertIn("DemoCleanup", alias.notes)

        self.assertTrue(AuditLog.objects.filter(action="INVIGILATION_STAFF_MATCH_CORRECTED").exists())


class InvigilationEquivalentRawNameVariantTests(TestCase):
    """Glued title prefixes and equivalent raw-name variant handling."""

    DEMO_DELTA_WITH_TITLE = "Ms. Demo Lorian Vela Deltara"
    DEMO_DELTA_PLAIN = "Demo Lorian Vela Deltara"
    UNRELATED_NAME = "Demo Lorian Vela Othera"

    @classmethod
    def setUpTestData(cls):
        cls.ac_head = _create_ac_head_user("invig_equiv_head")
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.demo_delta_user = User.objects.create_user(
            username="demo_delta.araimi",
            email="demo_delta.araimi@example.com",
            password="testpass123",
        )
        cls.demo_delta_profile = StaffProfile.objects.create(
            user=cls.demo_delta_user,
            name=cls.DEMO_DELTA_PLAIN,
            email="demo_delta.araimi@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.unrelated_user = User.objects.create_user(
            username="demo.unrelated",
            email="demo.unrelated@example.com",
            password="testpass123",
        )
        cls.unrelated_profile = StaffProfile.objects.create(
            user=cls.unrelated_user,
            name=cls.UNRELATED_NAME,
            email="demo.unrelated@example.com",
            role=role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.cycle = InvigilationCycle.objects.create(
            title="Equivalent Variant Cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.ac_head,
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
        cls.duty_a = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO3200",
            course_title="Variant A",
            room_number="B320",
            exam_index="V1",
            source_row_index=0,
        )
        cls.duty_b = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO3201",
            course_title="Variant B",
            room_number="B321",
            exam_index="V2",
            source_row_index=1,
        )
        cls.identity = invigilator_identity_key(cls.DEMO_DELTA_PLAIN)
        cls.assignment_title = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=cls.duty_a,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.DEMO_DELTA_WITH_TITLE,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        cls.assignment_plain = InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=cls.duty_b,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=cls.DEMO_DELTA_PLAIN,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )

    def test_glued_title_prefixes_normalize_to_same_identity(self):
        self.assertEqual(
            invigilator_identity_key(self.DEMO_DELTA_WITH_TITLE),
            invigilator_identity_key(self.DEMO_DELTA_PLAIN),
        )
        self.assertEqual(normalize_invigilator_name("Ms.DemoDelta"), "demodelta")
        self.assertEqual(normalize_invigilator_name("Ms. DemoDelta"), "demodelta")
        self.assertEqual(normalize_invigilator_name("Dr.Abdulrahim"), "abdulrahim")
        self.assertEqual(normalize_invigilator_name("Dr. Abdulrahim"), "abdulrahim")
        self.assertEqual(normalize_invigilator_name("Mr.Salim"), "salim")
        self.assertEqual(normalize_invigilator_name("Mr. Salim"), "salim")
        self.assertEqual(normalize_invigilator_name("Mrs.Noor"), "noor")
        self.assertEqual(normalize_invigilator_name("Mrs. Noor"), "noor")

    def test_demo_delta_variants_do_not_match_unrelated_staff(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        for raw in (self.DEMO_DELTA_WITH_TITLE, self.DEMO_DELTA_PLAIN):
            self.assertTrue(is_unsafe_token_only_match(raw, self.UNRELATED_NAME))
            ok, message = staff_matching_review_services.confirm_staff_name_match(
                user=self.ac_head,
                cycle=self.cycle,
                normalized_name=invigilator_identity_key(raw),
                staff_profile_id=self.unrelated_profile.pk,
            )
            self.assertFalse(ok, message)
            self.assertIn("surname anchor", message.casefold())

    def test_sync_merges_pending_equivalent_match_rows(self):
        InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name=self.DEMO_DELTA_WITH_TITLE,
            normalized_name="ms.demo lorian vela deltara",
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
        )
        InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name=self.DEMO_DELTA_PLAIN,
            normalized_name=self.identity,
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
        )
        report = refresh_pending_normalized_names(self.cycle)
        self.assertEqual(report["duplicates_merged"], 1)
        self.assertEqual(
            InvigilationStaffNameMatch.objects.filter(
                cycle=self.cycle,
                status=InvigilationStaffNameMatch.STATUS_PENDING,
            ).count(),
            1,
        )
        match = InvigilationStaffNameMatch.objects.get(cycle=self.cycle, normalized_name=self.identity)
        self.assertEqual(match.normalized_name, self.identity)

    def test_review_shows_equivalent_variant_note(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        variants = equivalent_variant_map(self.cycle)
        self.assertIn(self.identity, variants)
        self.assertIn(self.DEMO_DELTA_WITH_TITLE, variants[self.identity])
        self.assertIn(self.DEMO_DELTA_PLAIN, variants[self.identity])

        review_result = staff_matching_review_services.build_staff_matching_review(self.cycle)
        demo_delta_rows = [
            row for row in review_result.normal_rows
            if row.raw_name in {self.DEMO_DELTA_WITH_TITLE, self.DEMO_DELTA_PLAIN}
        ]
        self.assertEqual(len(demo_delta_rows), 1)
        self.assertEqual(demo_delta_rows[0].official_duty_count, 2)
        self.assertEqual(demo_delta_rows[0].linked_schedule_duty_count, 2)
        self.assertIn(self.DEMO_DELTA_PLAIN, demo_delta_rows[0].equivalent_raw_variants)

        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:staff_matching_review", kwargs={"pk": self.cycle.pk}))
        self.assertContains(resp, "Equivalent raw-name variant")
        self.assertContains(resp, self.DEMO_DELTA_PLAIN)

    def test_confirm_one_variant_updates_both_assignments_and_aliases(self):
        staff_matching_review_services.sync_staff_name_matches_for_cycle(self.cycle)
        ok, message = staff_matching_review_services.confirm_staff_name_match(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_name=self.identity,
            staff_profile_id=self.demo_delta_profile.pk,
            save_for_future=True,
        )
        self.assertTrue(ok, message)
        self.assignment_title.refresh_from_db()
        self.assignment_plain.refresh_from_db()
        self.assertEqual(self.assignment_title.staff_profile_id, self.demo_delta_profile.pk)
        self.assertEqual(self.assignment_plain.staff_profile_id, self.demo_delta_profile.pk)
        self.assertEqual(self.assignment_title.staff_name_raw, self.DEMO_DELTA_WITH_TITLE)
        self.assertEqual(self.assignment_plain.staff_name_raw, self.DEMO_DELTA_PLAIN)

        aliases = InvigilationStaffNameAlias.objects.filter(
            staff_profile=self.demo_delta_profile,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )
        self.assertEqual(aliases.count(), 1)
        for raw in (self.DEMO_DELTA_WITH_TITLE, self.DEMO_DELTA_PLAIN):
            lookup = staff_alias_services.lookup_alias_for_name(cycle=self.cycle, raw_name=raw)
            self.assertEqual(lookup.status, "MATCHED")
            self.assertEqual(lookup.profile_id, self.demo_delta_profile.pk)

    def test_confirm_applies_to_legacy_duplicate_pending_row(self):
        primary = InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name=self.DEMO_DELTA_WITH_TITLE,
            normalized_name="ms.demo lorian vela deltara",
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
        )
        duplicate = InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name=self.DEMO_DELTA_PLAIN,
            normalized_name=self.identity,
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
        )
        ok, message = staff_matching_review_services.confirm_staff_name_match(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_name=primary.normalized_name,
            staff_profile_id=self.demo_delta_profile.pk,
        )
        self.assertTrue(ok, message)
        duplicate.refresh_from_db()
        self.assertEqual(duplicate.status, InvigilationStaffNameMatch.STATUS_CONFIRMED)
        self.assertEqual(duplicate.staff_profile_id, self.demo_delta_profile.pk)
        self.assertTrue(
            AuditLog.objects.filter(action="INVIGILATION_STAFF_EQUIVALENT_VARIANT_MATCH_APPLIED").exists()
        )

    def test_confirmed_conflicting_variant_not_overwritten(self):
        InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name=self.DEMO_DELTA_PLAIN,
            normalized_name=self.identity,
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_CONFIRMED,
            staff_profile=self.unrelated_profile,
            confirmed_by=self.ac_head,
            confirmed_at=timezone.now(),
        )
        pending = InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name=self.DEMO_DELTA_WITH_TITLE,
            normalized_name="ms.demo_delta abdullah rashid al araimi",
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
        )
        ok, message = staff_matching_review_services.confirm_staff_name_match(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_name=pending.normalized_name,
            staff_profile_id=self.demo_delta_profile.pk,
        )
        self.assertTrue(ok, message)
        confirmed = InvigilationStaffNameMatch.objects.get(
            cycle=self.cycle,
            raw_name=self.DEMO_DELTA_PLAIN,
        )
        self.assertEqual(confirmed.staff_profile_id, self.unrelated_profile.pk)
        pending.refresh_from_db()
        self.assertEqual(pending.staff_profile_id, self.demo_delta_profile.pk)

    def test_left_unresolved_variant_not_overwritten(self):
        InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name=self.DEMO_DELTA_PLAIN,
            normalized_name=self.identity,
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED,
            confirmed_by=self.ac_head,
            confirmed_at=timezone.now(),
            remarks="Needs manual check",
        )
        pending = InvigilationStaffNameMatch.objects.create(
            cycle=self.cycle,
            raw_name=self.DEMO_DELTA_WITH_TITLE,
            normalized_name="ms.demo_delta abdullah rashid al araimi",
            source=InvigilationStaffNameMatch.SOURCE_SCHEDULE,
            status=InvigilationStaffNameMatch.STATUS_PENDING,
        )
        ok, message = staff_matching_review_services.confirm_staff_name_match(
            user=self.ac_head,
            cycle=self.cycle,
            normalized_name=pending.normalized_name,
            staff_profile_id=self.demo_delta_profile.pk,
        )
        self.assertTrue(ok, message)
        unresolved = InvigilationStaffNameMatch.objects.get(
            cycle=self.cycle,
            raw_name=self.DEMO_DELTA_PLAIN,
        )
        self.assertEqual(unresolved.status, InvigilationStaffNameMatch.STATUS_LEFT_UNRESOLVED)
        self.assertIsNone(unresolved.staff_profile_id)


class StaffProfileSearchNormalizationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.cycle = InvigilationCycle.objects.create(
            title="Search normalization cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit="Electrical, Electronics & Computer Engineering",
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=_create_ac_head_user("search_norm_head"),
            status=InvigilationCycle.STATUS_EXTRACTED,
        )
        cls.demo_alpha = StaffProfile.objects.create(
            user=User.objects.create_user(
                username="demo.supplemental.01",
                email="demo.supplemental.01@example.com",
                password="testpass123",
            ),
            name="Dr. Demo Supplemental Alpha",
            email="demo.supplemental.01@example.com",
            role=cls.role,
            unit="Mechanical & Chemical Engineering",
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.demo_beta = StaffProfile.objects.create(
            user=User.objects.create_user(
                username="demo.supplemental.02",
                email="demo.supplemental.02@example.com",
                password="testpass123",
            ),
            name="Demo Supplemental Beta",
            email="demo.supplemental.02@example.com",
            role=cls.role,
            unit="Mechanical & Chemical Engineering",
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.demo_epsilon = StaffProfile.objects.create(
            user=User.objects.create_user(
                username="demo.supplemental.05",
                email="demo.supplemental.05@example.com",
                password="testpass123",
            ),
            name="Ms. Demo Supplemental Epsilon",
            email="demo.supplemental.05@example.com",
            role=cls.role,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
        )

    def test_search_demo_alpha_finds_profile_across_engineering_unit(self):
        hits = search_staff_profiles("Dr. Demo Supplemental Alpha", cycle=self.cycle)
        self.assertTrue(any(hit.profile_id == self.demo_alpha.pk for hit in hits))

    def test_search_demo_beta_variant(self):
        hits = search_staff_profiles("Demo Supplemental Beta", cycle=self.cycle)
        self.assertTrue(any(hit.profile_id == self.demo_beta.pk for hit in hits))

    def test_demo_epsilon_spelling_variant_does_not_auto_confirm_without_mapping(self):
        from apps.exams_invigilation.services.staff_matching import match_staff_name

        result = match_staff_name("Ms. Demo Supplemental Epselon")
        self.assertIn(result.status, {"UNMATCHED", "AMBIGUOUS"})
        hits = search_staff_profiles("Epsilon", cycle=self.cycle)
        self.assertTrue(any(hit.profile_id == self.demo_epsilon.pk for hit in hits))
        self.assertLess(max(hit.score for hit in hits), 1.0)
