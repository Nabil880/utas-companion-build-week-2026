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
    PdfExtractionIssue,
    PdfExtractionRun,
    StaffDutyChartCell,
    StaffDutyChartRow,
)
from apps.exams_invigilation.services import (
    cycle_delete_services,
    query_services,
    staff_alias_services,
    staff_matching_review_services,
)
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key
from apps.exams_invigilation.template_readiness import inspect_template_readiness
from apps.workflows.models import AuditLog
from tests.test_exams_invigilation_permissions import SHARED_BRANCH, SHARED_UNIT, _create_ac_head_user, _create_staff_user

User = get_user_model()


def _build_cycle_with_extraction_data(
    *,
    head: User,
    title: str,
    status: str = InvigilationCycle.STATUS_EXTRACTED,
    exam_type: str = InvigilationCycle.EXAM_TYPE_FINAL,
) -> tuple[InvigilationCycle, InvigilationAssignment, StaffProfile]:
    role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
    staff_user = User.objects.create_user(
        username=f"invig.delete.staff.{title.casefold().replace(' ', '.')}",
        email=f"invig.delete.{title.casefold().replace(' ', '.')}@example.com",
        password="testpass123",
    )
    staff_profile = StaffProfile.objects.create(
        user=staff_user,
        name=f"Delete Test Staff {title}",
        email=staff_user.email,
        role=role,
        unit=SHARED_UNIT,
        department="Engineering & Technology",
        branch=SHARED_BRANCH,
    )
    cycle = InvigilationCycle.objects.create(
        title=title,
        academic_year="2025/2026",
        semester="Semester 2",
        unit=SHARED_UNIT,
        branch=SHARED_BRANCH,
        exam_type=exam_type,
        created_by=head,
        status=status,
    )
    run = PdfExtractionRun.objects.create(
        cycle=cycle,
        run_number=1,
        status=PdfExtractionRun.STATUS_COMPLETED,
        blocking_issue_count=0,
    )
    PdfExtractionIssue.objects.create(
        extraction_run=run,
        severity=PdfExtractionIssue.SEVERITY_INFO,
        issue_code="TEST_INFO",
        message="Test issue",
    )
    session = ExamSession.objects.create(
        cycle=cycle,
        exam_day="Monday",
        exam_date=date(2026, 6, 1),
        start_time=time(9, 0),
        sort_key="2026-06-01T09:00",
    )
    duty = ExamDuty.objects.create(
        cycle=cycle,
        session=session,
        course_code="EGCO3999",
        exam_index="M1",
        source_row_index=1,
    )
    chart_row = StaffDutyChartRow.objects.create(
        extraction_run=run,
        serial_number="1",
        staff_name_raw="Mr. Delete Test Staff",
        staff_profile=staff_profile,
    )
    StaffDutyChartCell.objects.create(
        chart_row=chart_row,
        column_index=1,
        duty_code_raw="M1",
        duty_code_normalized="M1",
        linked_exam_duty=duty,
    )
    assignment = InvigilationAssignment.objects.create(
        cycle=cycle,
        exam_duty=duty,
        role=InvigilationAssignment.ROLE_INVIGILATOR_1,
        staff_name_raw="Mr. Delete Test Staff",
        staff_profile=staff_profile,
        match_status=InvigilationAssignment.MATCH_MATCHED,
        status=InvigilationAssignment.STATUS_DRAFT,
    )
    InvigilationStaffNameMatch.objects.create(
        cycle=cycle,
        raw_name="Mr. Delete Test Staff",
        normalized_name=invigilator_identity_key("Mr. Delete Test Staff"),
        staff_profile=staff_profile,
        status=InvigilationStaffNameMatch.STATUS_CONFIRMED,
    )
    return cycle, assignment, staff_profile


class InvigilationCycleDeleteServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_delete_head")
        cls.other_staff = _create_staff_user("invig_delete_other", "Other Staff")

    def _create_delete_fixture(self, label: str):
        cycle, assignment, staff_profile = _build_cycle_with_extraction_data(
            head=self.head,
            title=f"Delete Cycle {label}",
        )
        raw_name = f"Mr. Preserved Correction {label}"
        alias = InvigilationStaffNameAlias.objects.create(
            raw_name=raw_name,
            normalized_name=invigilator_identity_key(raw_name),
            staff_profile=staff_profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            source=InvigilationStaffNameAlias.SOURCE_IMPORTED,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
            source_cycle=cycle,
        )
        conflicted_alias = InvigilationStaffNameAlias.objects.create(
            raw_name=f"Mr. Conflicted {label}",
            normalized_name=invigilator_identity_key(f"Mr. Conflicted {label}"),
            staff_profile=staff_profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_CONFLICTED,
        )
        return cycle, assignment, staff_profile, alias, conflicted_alias

    def test_delete_unpublished_removes_cycle_specific_data(self):
        cycle, _, _, _, _ = self._create_delete_fixture("unpublished")
        cycle_id = cycle.pk
        run_id = cycle.extraction_runs.first().pk
        result = cycle_delete_services.delete_invigilation_cycle(user=self.head, cycle=cycle)
        self.assertTrue(result.ok)
        self.assertEqual(result.deleted_counts.assignments, 1)
        self.assertEqual(result.deleted_counts.extraction_runs, 1)
        self.assertFalse(InvigilationCycle.objects.filter(pk=cycle_id).exists())
        self.assertFalse(PdfExtractionRun.objects.filter(pk=run_id).exists())
        self.assertEqual(InvigilationAssignment.objects.filter(cycle_id=cycle_id).count(), 0)
        self.assertEqual(InvigilationStaffNameMatch.objects.filter(cycle_id=cycle_id).count(), 0)
        self.assertEqual(StaffDutyChartRow.objects.filter(extraction_run__cycle_id=cycle_id).count(), 0)

    def test_saved_corrections_survive_and_source_cycle_cleared(self):
        cycle, _, _, alias, conflicted_alias = self._create_delete_fixture("corrections")
        alias_id = alias.pk
        conflicted_id = conflicted_alias.pk
        cycle_delete_services.delete_invigilation_cycle(user=self.head, cycle=cycle)
        alias.refresh_from_db()
        conflicted_alias.refresh_from_db()
        self.assertIsNone(alias.source_cycle_id)
        self.assertEqual(alias.status, InvigilationStaffNameAlias.STATUS_ACTIVE)
        self.assertEqual(conflicted_alias.status, InvigilationStaffNameAlias.STATUS_CONFLICTED)
        self.assertTrue(InvigilationStaffNameAlias.objects.filter(pk=alias_id).exists())
        self.assertTrue(InvigilationStaffNameAlias.objects.filter(pk=conflicted_id).exists())

    def test_staff_profiles_and_users_survive(self):
        cycle, _, staff_profile, _, _ = self._create_delete_fixture("profiles")
        profile_id = staff_profile.pk
        user_id = staff_profile.user_id
        cycle_delete_services.delete_invigilation_cycle(user=self.head, cycle=cycle)
        self.assertTrue(StaffProfile.objects.filter(pk=profile_id).exists())
        self.assertTrue(User.objects.filter(pk=user_id).exists())

    def test_templates_untouched(self):
        cycle, _, _, _, _ = self._create_delete_fixture("templates")
        before = inspect_template_readiness()
        cycle_delete_services.delete_invigilation_cycle(user=self.head, cycle=cycle)
        after = inspect_template_readiness()
        self.assertEqual(before.files_found, after.files_found)
        self.assertEqual(before.ok, after.ok)

    def test_audit_event_written_with_counts(self):
        cycle, _, _, _, _ = self._create_delete_fixture("audit")
        cycle_delete_services.delete_invigilation_cycle(
            user=self.head,
            cycle=cycle,
            reason="test deletion",
        )
        audit = AuditLog.objects.filter(action="INVIGILATION_CYCLE_DELETED").order_by("-id").first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.after["reason"], "test deletion")
        self.assertIn("deleted_counts", audit.after)
        self.assertGreaterEqual(audit.after["saved_corrections_preserved_count"], 2)
        self.assertEqual(audit.after["source_cycle_corrections_cleared"], 1)
        self.assertEqual(audit.after["actor_username"], self.head.username)


class InvigilationPublishedCycleDeleteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_delete_pub_head")
        cls.cycle, cls.assignment, cls.staff_profile = _build_cycle_with_extraction_data(
            head=cls.head,
            title="Delete Published Cycle",
            status=InvigilationCycle.STATUS_NEEDS_REVIEW,
        )
        cls.staff_user = cls.staff_profile.user
        cls.cycle.extraction_confirmed_at = timezone.now()
        cls.cycle.save(update_fields=["extraction_confirmed_at"])
        cls.assignment.status = InvigilationAssignment.STATUS_ACTIVE
        cls.assignment.save(update_fields=["status"])
        cls.cycle.status = InvigilationCycle.STATUS_PUBLISHED
        cls.cycle.published_at = timezone.now()
        cls.cycle.published_by = cls.head
        cls.cycle.save(update_fields=["status", "published_at", "published_by"])

    def test_deleting_published_cycle_removes_staff_visible_duties(self):
        self.assertEqual(query_services.my_invigilation_assignments(self.staff_user).count(), 1)
        cycle_delete_services.delete_invigilation_cycle(user=self.head, cycle=self.cycle)
        self.assertEqual(query_services.my_invigilation_assignments(self.staff_user).count(), 0)


class InvigilationCycleDeletePermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_delete_perm_head")
        cls.other_staff = _create_staff_user("invig_delete_perm_other", "Other Staff")
        cls.draft_cycle, _, _ = _build_cycle_with_extraction_data(
            head=cls.head,
            title="Delete Permission Draft",
        )
        cls.published_cycle, cls.published_assignment, _ = _build_cycle_with_extraction_data(
            head=cls.head,
            title="Delete Permission Published",
            status=InvigilationCycle.STATUS_NEEDS_REVIEW,
            exam_type=InvigilationCycle.EXAM_TYPE_MIDTERM,
        )
        cls.published_cycle.extraction_confirmed_at = timezone.now()
        cls.published_cycle.save(update_fields=["extraction_confirmed_at"])
        cls.published_assignment.status = InvigilationAssignment.STATUS_ACTIVE
        cls.published_assignment.save(update_fields=["status"])
        cls.published_cycle.status = InvigilationCycle.STATUS_PUBLISHED
        cls.published_cycle.published_at = timezone.now()
        cls.published_cycle.published_by = cls.head
        cls.published_cycle.save(update_fields=["status", "published_at", "published_by"])

    def test_unauthorized_staff_cannot_delete(self):
        client = Client()
        client.force_login(self.other_staff)
        resp = client.get(
            reverse("exams_invigilation:cycle_delete_confirm", kwargs={"pk": self.draft_cycle.pk})
        )
        self.assertEqual(resp.status_code, 403)
        resp = client.post(reverse("exams_invigilation:cycle_delete", kwargs={"pk": self.draft_cycle.pk}))
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(InvigilationCycle.objects.filter(pk=self.draft_cycle.pk).exists())

    def test_head_can_delete_via_ui(self):
        client = Client()
        client.force_login(self.head)
        resp = client.get(
            reverse("exams_invigilation:cycle_delete_confirm", kwargs={"pk": self.draft_cycle.pk})
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(
            resp,
            "Saved staff-name corrections and staff profiles will remain available for future cycles.",
        )
        resp = client.post(reverse("exams_invigilation:cycle_delete", kwargs={"pk": self.draft_cycle.pk}))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], reverse("exams_invigilation:cycle_list"))
        self.assertFalse(InvigilationCycle.objects.filter(pk=self.draft_cycle.pk).exists())

    def test_published_delete_requires_strong_confirmation(self):
        client = Client()
        client.force_login(self.head)
        resp = client.post(
            reverse("exams_invigilation:cycle_delete", kwargs={"pk": self.published_cycle.pk})
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(InvigilationCycle.objects.filter(pk=self.published_cycle.pk).exists())
        resp = client.post(
            reverse("exams_invigilation:cycle_delete", kwargs={"pk": self.published_cycle.pk}),
            {"confirm_published": "yes"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(InvigilationCycle.objects.filter(pk=self.published_cycle.pk).exists())


class InvigilationPurgeCyclesCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_purge_head")
        cls.cycle_one, _, cls.profile = _build_cycle_with_extraction_data(
            head=cls.head,
            title="Purge Cycle One",
        )
        cls.cycle_two, _, _ = _build_cycle_with_extraction_data(
            head=cls.head,
            title="Purge Cycle Two",
            exam_type=InvigilationCycle.EXAM_TYPE_MIDTERM,
        )
        InvigilationStaffNameAlias.objects.create(
            raw_name="Mr. Purge Preserved",
            normalized_name=invigilator_identity_key("Mr. Purge Preserved"),
            staff_profile=cls.profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
            source_cycle=cls.cycle_one,
        )

    def test_purge_dry_run_does_not_delete(self):
        out = StringIO()
        call_command("purge_invigilation_cycles", "--dry-run", stdout=out)
        self.assertEqual(InvigilationCycle.objects.count(), 2)
        self.assertIn("Dry-run only", out.getvalue())

    def test_purge_apply_deletes_cycles_and_preserves_corrections(self):
        corrections_before = InvigilationStaffNameAlias.objects.count()
        out = StringIO()
        call_command(
            "purge_invigilation_cycles",
            "--apply",
            "--confirm",
            "--unit",
            SHARED_UNIT,
            "--branch",
            SHARED_BRANCH,
            "--actor-username",
            self.head.username,
            stdout=out,
        )
        self.assertEqual(InvigilationCycle.objects.count(), 0)
        self.assertEqual(InvigilationStaffNameAlias.objects.count(), corrections_before)
        self.assertIn("Deleted 2 cycle(s)", out.getvalue())


class InvigilationRecreateCycleAfterDeleteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.head = _create_ac_head_user("invig_recreate_head")
        cls.role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        cls.target_user = User.objects.create_user(
            username="invig.recreate.target",
            email="invig.recreate.target@example.com",
            password="testpass123",
        )
        cls.target_profile = StaffProfile.objects.create(
            user=cls.target_user,
            name="Recreate Mapped Person",
            email="invig.recreate.target@example.com",
            role=cls.role,
            unit=SHARED_UNIT,
            department="Engineering & Technology",
            branch=SHARED_BRANCH,
        )
        cls.raw_name = "Mr. Recreate PDF Variant"
        cls.normalized = invigilator_identity_key(cls.raw_name)
        InvigilationStaffNameAlias.objects.create(
            raw_name=cls.raw_name,
            normalized_name=cls.normalized,
            staff_profile=cls.target_profile,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            status=InvigilationStaffNameAlias.STATUS_ACTIVE,
        )

    def _seed_cycle(self, title: str) -> InvigilationCycle:
        cycle, _, _ = _build_cycle_with_extraction_data(head=self.head, title=title)
        return cycle

    def test_recreate_same_term_exam_type_after_delete(self):
        cycle = self._seed_cycle("Recreate Term Slot")
        academic_year = cycle.academic_year
        semester = cycle.semester
        exam_type = cycle.exam_type
        cycle_delete_services.delete_invigilation_cycle(user=self.head, cycle=cycle)
        new_cycle = InvigilationCycle.objects.create(
            title="Recreated cycle",
            academic_year=academic_year,
            semester=semester,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=exam_type,
            created_by=self.head,
            status=InvigilationCycle.STATUS_DRAFT,
        )
        self.assertIsNotNone(new_cycle.pk)

    def test_saved_corrections_auto_apply_on_new_cycle(self):
        cycle = self._seed_cycle("Recreate Auto Apply")
        academic_year = cycle.academic_year
        semester = cycle.semester
        exam_type = cycle.exam_type
        cycle_delete_services.delete_invigilation_cycle(user=self.head, cycle=cycle)
        new_cycle = InvigilationCycle.objects.create(
            title="Recreated auto-apply cycle",
            academic_year=academic_year,
            semester=semester,
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=exam_type,
            created_by=self.head,
            status=InvigilationCycle.STATUS_EXTRACTED,
        )
        PdfExtractionRun.objects.create(
            cycle=new_cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
            blocking_issue_count=0,
        )
        session = ExamSession.objects.create(
            cycle=new_cycle,
            exam_day="Tuesday",
            exam_date=date(2026, 6, 2),
            start_time=time(10, 0),
            sort_key="2026-06-02T10:00",
        )
        duty = ExamDuty.objects.create(
            cycle=new_cycle,
            session=session,
            course_code="EGCO5000",
            exam_index="M2",
            source_row_index=1,
        )
        assignment = InvigilationAssignment.objects.create(
            cycle=new_cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw=self.raw_name,
            staff_profile=None,
            match_status=InvigilationAssignment.MATCH_UNMATCHED,
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        staff_matching_review_services.sync_staff_name_matches_for_cycle(new_cycle)
        staff_alias_services.apply_saved_aliases_to_cycle(user=self.head, cycle=new_cycle, auto_apply=True)
        assignment.refresh_from_db()
        self.assertEqual(assignment.staff_profile_id, self.target_profile.pk)
        self.assertEqual(assignment.match_status, InvigilationAssignment.MATCH_ALIAS_MATCHED)
