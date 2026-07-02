"""Phase CGA-2B: section contribution tracking and coordinator review."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.final_results.models import (
    FinalResultsLabMark,
    FinalResultsOffering,
    FinalResultsRosterEntry,
    FinalResultsSectionContribution,
    FinalResultsTheoryMark,
)
from apps.final_results.services import (
    ensure_assessment_scheme,
    ensure_blank_mark_records_for_offering,
    section_contribution_editable_by_lecturer,
    sync_section_contributions,
    user_may_edit_marks_for_roster_entry,
    user_may_mutate_offering,
    user_may_review_section_contribution,
    user_may_submit_section_to_coordinator,
)
from apps.workflows.models import AuditLog, Task, WorkflowInstance

User = get_user_model()


class SectionContributionsFixtureMixin:
    @classmethod
    def _setup_users_and_cdp(cls):
        cls.course = Course.objects.create(
            code="EGCO4600",
            title="Section Contributions Course",
            active=True,
            course_type=2,
        )
        cls.coordinator = User.objects.create_user(
            username="cga2b_coord",
            email="cga2b.coord@example.com",
            password="pass-coord",
        )
        cls.lecturer_one = User.objects.create_user(
            username="cga2b_lec1",
            email="cga2b.lec1@example.com",
            password="pass-lec1",
        )
        cls.lecturer_two = User.objects.create_user(
            username="cga2b_lec2",
            email="cga2b.lec2@example.com",
            password="pass-lec2",
        )
        cls.signer = User.objects.create_user(
            username="cga2b_signer",
            email="cga2b.signer@example.com",
            password="pass-signer",
        )
        cls.outsider = User.objects.create_user(
            username="cga2b_outsider",
            email="cga2b.outsider@example.com",
            password="pass-outsider",
        )
        cls.lab_assignee = User.objects.create_user(
            username="cga2b_labhandler",
            email="cga2b.lab@example.com",
            password="pass-lab",
        )
        StaffProfile.objects.create(
            user=cls.lab_assignee,
            name="Lab Handler",
            email=cls.lab_assignee.email,
            designation="Lecturer",
            specialization="Computer Engineering",
        )
        cls.cdp = CDPDocument.objects.create(
            owner=cls.coordinator,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={
                "faculty": [
                    {
                        "name": "Lecturer One",
                        "email": cls.lecturer_one.email,
                        "schedule": [{"section": "01", "days": "Sun", "time": "09:00"}],
                    },
                    {
                        "name": "Lecturer Two",
                        "email": cls.lecturer_two.email,
                        "schedule": [{"section": "02", "days": "Mon", "time": "10:00"}],
                    },
                    {
                        "name": "Signer",
                        "email": cls.signer.email,
                        "schedule": [{"section": "03", "days": "Tue", "time": "11:00"}],
                    },
                    {
                        "name": "Days Only",
                        "email": "daysonly@example.com",
                        "schedule": [{"section": "", "days": "Wed", "time": "12:00"}],
                    },
                ],
                "prepared_by": [{"staff_user_id": str(cls.signer.id), "staff_name": "Signer"}],
            },
        )

    @classmethod
    def _offering(cls, *, created_by=None, source_cdp=None):
        created_by = created_by or cls.coordinator
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=created_by,
        )
        return FinalResultsOffering.objects.create(
            course=cls.course,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            source_cdp=source_cdp,
            workflow=wf,
            created_by=created_by,
        )

    @classmethod
    def _offering_with_roster(cls):
        offering = cls._offering(source_cdp=cls.cdp)
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="S1",
            student_name="Student One",
            section_number="1",
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="S2",
            student_name="Student Two",
            section_number="2",
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        sync_section_contributions(offering)
        return offering


class SyncSectionContributionsTests(SectionContributionsFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users_and_cdp()

    def test_creates_rows_for_non_coordinator_section_lecturers(self):
        offering = self._offering(source_cdp=self.cdp)
        result = sync_section_contributions(offering)
        self.assertEqual(result.created, 2)
        self.assertEqual(result.existing, 0)
        contribution = FinalResultsSectionContribution.objects.get(offering=offering, section_label="1")
        self.assertEqual(contribution.lecturer_id, self.lecturer_one.id)

    def test_excludes_coordinator_only_and_signature_staff(self):
        offering = self._offering(source_cdp=self.cdp)
        sync_section_contributions(offering)
        labels = set(
            FinalResultsSectionContribution.objects.filter(offering=offering).values_list("section_label", flat=True)
        )
        self.assertEqual(labels, {"1", "2"})
        self.assertFalse(FinalResultsSectionContribution.objects.filter(section_label="3").exists())

    def test_sync_is_idempotent(self):
        offering = self._offering(source_cdp=self.cdp)
        first = sync_section_contributions(offering)
        second = sync_section_contributions(offering)
        self.assertEqual(first.created, 2)
        self.assertEqual(second.created, 0)
        self.assertEqual(second.existing, 2)
        self.assertEqual(FinalResultsSectionContribution.objects.filter(offering=offering).count(), 2)

    def test_legacy_offering_skips_sync(self):
        offering = self._offering(source_cdp=None)
        result = sync_section_contributions(offering)
        self.assertEqual(result.created, 0)
        self.assertFalse(FinalResultsSectionContribution.objects.filter(offering=offering).exists())


class SectionWorkflowActionTests(SectionContributionsFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users_and_cdp()
        cls.offering = cls._offering_with_roster()

    def test_lecturer_submits_section_to_coordinator(self):
        self.client.login(username="cga2b_lec1", password="pass-lec1")
        response = self.client.post(
            reverse("final_results_section_submit", kwargs={"pk": self.offering.pk, "section_label": "1"})
        )
        self.assertEqual(response.status_code, 302)
        contribution = FinalResultsSectionContribution.objects.get(offering=self.offering, section_label="1")
        self.assertEqual(contribution.status, FinalResultsSectionContribution.STATUS_SUBMITTED)
        self.assertIsNotNone(contribution.submitted_at)
        self.assertTrue(
            AuditLog.objects.filter(action="FINAL_RESULTS_SECTION_SUBMITTED", entity_id=str(self.offering.pk)).exists()
        )

    def test_submitted_section_locks_lecturer_marks_entry(self):
        contribution = FinalResultsSectionContribution.objects.get(offering=self.offering, section_label="1")
        contribution.status = FinalResultsSectionContribution.STATUS_SUBMITTED
        contribution.save(update_fields=["status"])
        row = self.offering.roster_entries.get(section_number="1")
        self.assertFalse(user_may_edit_marks_for_roster_entry(self.lecturer_one, self.offering, row))

    def test_coordinator_confirms_section(self):
        contribution = FinalResultsSectionContribution.objects.get(offering=self.offering, section_label="1")
        contribution.status = FinalResultsSectionContribution.STATUS_SUBMITTED
        contribution.save(update_fields=["status"])
        self.client.login(username="cga2b_coord", password="pass-coord")
        response = self.client.post(
            reverse("final_results_section_confirm", kwargs={"pk": self.offering.pk, "section_label": "1"}),
            {"coordinator_note": "Looks good"},
        )
        self.assertEqual(response.status_code, 302)
        contribution.refresh_from_db()
        self.assertEqual(contribution.status, FinalResultsSectionContribution.STATUS_CONFIRMED)
        self.assertEqual(contribution.reviewed_by_id, self.coordinator.id)

    def test_coordinator_returns_section_with_note(self):
        contribution = FinalResultsSectionContribution.objects.get(offering=self.offering, section_label="1")
        contribution.status = FinalResultsSectionContribution.STATUS_SUBMITTED
        contribution.save(update_fields=["status"])
        self.client.login(username="cga2b_coord", password="pass-coord")
        response = self.client.post(
            reverse("final_results_section_return", kwargs={"pk": self.offering.pk, "section_label": "1"}),
            {"return_note": "Please revise mid marks"},
        )
        self.assertEqual(response.status_code, 302)
        contribution.refresh_from_db()
        self.assertEqual(contribution.status, FinalResultsSectionContribution.STATUS_RETURNED)
        self.assertEqual(contribution.coordinator_notes, "Please revise mid marks")
        row = self.offering.roster_entries.get(section_number="1")
        self.assertTrue(section_contribution_editable_by_lecturer(contribution))
        self.assertTrue(user_may_edit_marks_for_roster_entry(self.lecturer_one, self.offering, row))

    def test_lecturer_cannot_submit_unassigned_section(self):
        self.client.login(username="cga2b_lec1", password="pass-lec1")
        response = self.client.post(
            reverse("final_results_section_submit", kwargs={"pk": self.offering.pk, "section_label": "2"})
        )
        self.assertEqual(response.status_code, 403)

    def test_outsider_cannot_submit_or_confirm(self):
        self.client.login(username="cga2b_outsider", password="pass-outsider")
        submit = self.client.post(
            reverse("final_results_section_submit", kwargs={"pk": self.offering.pk, "section_label": "1"})
        )
        self.assertEqual(submit.status_code, 403)
        confirm = self.client.post(
            reverse("final_results_section_confirm", kwargs={"pk": self.offering.pk, "section_label": "1"})
        )
        self.assertEqual(confirm.status_code, 403)

    def test_signature_staff_cannot_submit(self):
        self.assertFalse(user_may_submit_section_to_coordinator(self.signer, self.offering, "3"))

    def test_approval_lock_blocks_section_status_changes_for_submitted_to_pc(self):
        self.offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC
        self.offering.save(update_fields=["approval_status"])
        self.assertFalse(user_may_submit_section_to_coordinator(self.lecturer_one, self.offering, "1"))
        self.assertFalse(user_may_review_section_contribution(self.coordinator, self.offering, "1"))

    def test_approval_lock_blocks_section_status_changes(self):
        self.offering.approval_status = FinalResultsOffering.APPROVAL_SUBMITTED_TO_AC_VERIFIER
        self.offering.save(update_fields=["approval_status"])
        self.assertFalse(user_may_submit_section_to_coordinator(self.lecturer_one, self.offering, "1"))
        self.assertFalse(user_may_review_section_contribution(self.coordinator, self.offering, "1"))


class TheoryEntrySectionContributionTests(SectionContributionsFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users_and_cdp()
        cls.offering = cls._offering_with_roster()

    def test_lecturer_can_save_assigned_section_only(self):
        row1 = self.offering.roster_entries.get(section_number="1")
        row2 = self.offering.roster_entries.get(section_number="2")
        self.client.login(username="cga2b_lec1", password="pass-lec1")
        response = self.client.post(
            reverse("final_results_theory_entry", kwargs={"pk": self.offering.pk}),
            {
                f"test1_mark_{row1.id}": "8",
                f"final_exam_mark_{row1.id}": "18",
                f"test1_mark_{row2.id}": "99",
            },
        )
        self.assertEqual(response.status_code, 302)
        tm1 = FinalResultsTheoryMark.objects.get(roster_entry=row1)
        tm2 = FinalResultsTheoryMark.objects.get(roster_entry=row2)
        self.assertEqual(str(tm1.test1_mark), "8.00")
        self.assertIsNone(tm2.test1_mark)

    def test_submitted_contribution_blocks_lecturer_theory_post(self):
        contribution = FinalResultsSectionContribution.objects.get(offering=self.offering, section_label="1")
        contribution.status = FinalResultsSectionContribution.STATUS_SUBMITTED
        contribution.save(update_fields=["status"])
        row1 = self.offering.roster_entries.get(section_number="1")
        self.client.login(username="cga2b_lec1", password="pass-lec1")
        response = self.client.post(
            reverse("final_results_theory_entry", kwargs={"pk": self.offering.pk}),
            {f"test1_mark_{row1.id}": "8"},
        )
        self.assertEqual(response.status_code, 200)
        tm1 = FinalResultsTheoryMark.objects.get(roster_entry=row1)
        self.assertIsNone(tm1.test1_mark)

    def test_coordinator_can_access_theory_entry(self):
        self.client.login(username="cga2b_coord", password="pass-coord")
        response = self.client.get(reverse("final_results_theory_entry", kwargs={"pk": self.offering.pk}))
        self.assertEqual(response.status_code, 200)

    def test_lecturer_can_save_status_for_assigned_section_only(self):
        row1 = self.offering.roster_entries.get(section_number="1")
        row2 = self.offering.roster_entries.get(section_number="2")
        self.client.login(username="cga2b_lec1", password="pass-lec1")
        response = self.client.post(
            reverse("final_results_theory_entry", kwargs={"pk": self.offering.pk}),
            {
                f"exam_status_{row1.id}": FinalResultsTheoryMark.EXAM_STATUS_WITHDRAWN,
                f"exam_status_{row2.id}": FinalResultsTheoryMark.EXAM_STATUS_DEBARRED,
            },
        )
        self.assertEqual(response.status_code, 302)
        tm1 = FinalResultsTheoryMark.objects.get(roster_entry=row1)
        tm2 = FinalResultsTheoryMark.objects.get(roster_entry=row2)
        self.assertEqual(tm1.exam_status, FinalResultsTheoryMark.EXAM_STATUS_WITHDRAWN)
        self.assertEqual(tm2.exam_status, FinalResultsTheoryMark.EXAM_STATUS_TOOK_EXAM)


class LabEntrySectionContributionTests(SectionContributionsFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users_and_cdp()
        cls.offering = cls._offering_with_roster()

    def test_section_lecturer_direct_lab_entry_respects_section(self):
        row1 = self.offering.roster_entries.get(section_number="1")
        row2 = self.offering.roster_entries.get(section_number="2")
        self.client.login(username="cga2b_lec1", password="pass-lec1")
        response = self.client.post(
            reverse("final_results_lab_entry", kwargs={"pk": self.offering.pk}),
            {
                f"act_{row1.id}_1": "5",
                f"act_{row2.id}_1": "9",
            },
        )
        self.assertEqual(response.status_code, 302)
        lm1 = FinalResultsLabMark.objects.get(roster_entry=row1)
        lm2 = FinalResultsLabMark.objects.get(roster_entry=row2)
        self.assertTrue(lm1.activities.filter(activity_no=1, mark=Decimal("5")).exists())
        self.assertFalse(lm2.activities.filter(activity_no=1).exclude(mark__isnull=True).exists())

    def test_task_assignee_still_edits_all_sections(self):
        row2 = self.offering.roster_entries.get(section_number="2")
        self.client.login(username="cga2b_coord", password="pass-coord")
        self.client.post(
            reverse("final_results_lab_entry_request_create", kwargs={"pk": self.offering.pk}),
            {"assignee_id": str(self.lab_assignee.id)},
        )
        task = Task.objects.get(task_type="FINAL_RESULTS_LAB_ENTRY")
        self.client.logout()
        self.client.login(username="cga2b_labhandler", password="pass-lab")
        response = self.client.post(
            reverse("final_results_lab_entry_task", kwargs={"task_id": task.id}),
            {f"act_{row2.id}_1": "7"},
        )
        self.assertEqual(response.status_code, 302)
        lm2 = FinalResultsLabMark.objects.get(roster_entry=row2)
        self.assertEqual(
            str(lm2.activities.get(activity_no=1).mark),
            "7.00",
        )


class MutateOfferingRegressionTests(SectionContributionsFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users_and_cdp()
        cls.offering = cls._offering(created_by=cls.lecturer_one, source_cdp=cls.cdp)

    def test_user_may_mutate_offering_unchanged_for_creator(self):
        self.assertTrue(user_may_mutate_offering(self.lecturer_one, self.offering))
        self.assertFalse(user_may_mutate_offering(self.coordinator, self.offering))
