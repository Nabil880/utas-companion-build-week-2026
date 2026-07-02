"""Phase CGA-2C: coordinator-only formal CGA submit gate."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Committee, CommitteeMembership, Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.final_results.models import (
    FinalResultsLabActivityMark,
    FinalResultsLabMark,
    FinalResultsOffering,
    FinalResultsRosterEntry,
    FinalResultsSectionContribution,
    FinalResultsTheoryMark,
)
from apps.final_results.services import (
    confirm_section_contribution,
    ensure_assessment_scheme,
    ensure_blank_mark_records_for_offering,
    offering_sections_ready_for_coordinator_submit,
    sync_section_contributions,
    user_may_mutate_offering,
    user_may_submit_offering_for_approval,
    user_may_submit_offering_to_ac,
)
from apps.workflows.models import WorkflowInstance

User = get_user_model()

_APPROVAL_SIGNATURE_DATA_URL = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class CoordinatorSubmitGateFixtureMixin:
    @classmethod
    def _setup_users(cls):
        cls.course = Course.objects.create(
            code="EGCO4700",
            title="Coordinator Submit Course",
            active=True,
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        cls.coordinator = User.objects.create_user(
            username="cga2c_coord",
            email="cga2c.coord@example.com",
            password="pass-coord",
        )
        cls.lecturer = User.objects.create_user(
            username="cga2c_lec",
            email="cga2c.lec@example.com",
            password="pass-lec",
        )
        cls.creator_not_coord = User.objects.create_user(
            username="cga2c_creator",
            email="cga2c.creator@example.com",
            password="pass-creator",
        )
        cls.ac_user = User.objects.create_user(username="cga2c_ac", email="cga2c.ac@example.com", password="pass-ac")
        cls.pc_user = User.objects.create_user(
            username="cga2c_pc", email="cga2c.pc@example.com", password="pass-pc"
        )
        role_pc = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )[0]
        StaffProfile.objects.create(
            user=cls.coordinator,
            name="Coordinator",
            email=cls.coordinator.email,
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
        )
        StaffProfile.objects.create(
            user=cls.pc_user,
            name="CGA PC",
            email=cls.pc_user.email,
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
            role=role_pc,
        )
        StaffProfile.objects.create(
            user=cls.ac_user,
            name="AC Verifier",
            email=cls.ac_user.email,
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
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
                        "name": "Lecturer",
                        "email": cls.lecturer.email,
                        "schedule": [{"section": "01", "days": "Sun", "time": "09:00"}],
                    },
                ],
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
    def _ready_offering(cls, *, created_by=None, source_cdp=None):
        offering = cls._offering(created_by=created_by, source_cdp=source_cdp)
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="S1",
            student_name="Student One",
            section_number="1",
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        offering.mid_exam_date = timezone.now().date()
        offering.final_exam_date = timezone.now().date()
        offering.merged_report_total_registered = 1
        offering.merged_report_debar_count = 0
        offering.merged_report_mfe_count = 0
        offering.merged_report_cheating_cases_count = 0
        offering.merged_report_withdrawn_count = 0
        offering.merged_report_total_took_final = 1
        offering.merged_report_observations = "Obs"
        offering.merged_report_recommendations = "Recs"
        offering.save()
        tm = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        tm.test1_mark = Decimal("12")
        tm.mid_mark = Decimal("16")
        tm.test2_mark = Decimal("12")
        tm.final_exam_mark = Decimal("40")
        tm.save()
        if source_cdp:
            sync_section_contributions(offering)
        return offering

    @classmethod
    def _ac_committee(cls):
        committee = Committee.objects.create(
            name="Assessment Committee",
            scope_level="UNIT",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            active=True,
            created_by=cls.coordinator,
        )
        CommitteeMembership.objects.create(committee=committee, staff_profile=cls.ac_user.staff_profile, role="MEMBER")
        return committee

    def _confirm_all_sections(self, offering):
        sync_section_contributions(offering)
        for contribution in offering.section_contributions.all():
            if contribution.status != FinalResultsSectionContribution.STATUS_CONFIRMED:
                contribution.status = FinalResultsSectionContribution.STATUS_SUBMITTED
                contribution.save(update_fields=["status"])
                confirm_section_contribution(contribution=contribution, reviewer=self.coordinator)

    @classmethod
    def _submit_post_data(cls, pc_user_id=None):
        return {
            "signature_data": _APPROVAL_SIGNATURE_DATA_URL,
            "pc_reviewer_user_id": str(pc_user_id or cls.pc_user.id),
        }

    @classmethod
    def _fill_all_lab_marks(cls, offering):
        scheme = offering.assessment_scheme_json
        activity_count = int(
            scheme["components"]["lab"]["items"]["lab_activity"]["activity_count"]
        )
        for entry in offering.roster_entries.all():
            lab_mark = entry.lab_marks
            for activity_no in range(1, activity_count + 1):
                FinalResultsLabActivityMark.objects.filter(
                    lab_mark=lab_mark,
                    activity_no=activity_no,
                ).update(mark=Decimal("40"))
            lab_mark.lab_mid_assessment_mark = Decimal("8")
            lab_mark.lab_final_assessment_mark = Decimal("8")
            lab_mark.save()

    @classmethod
    def _ready_lab_offering(cls, *, created_by=None):
        lab_course = Course.objects.create(
            code=f"EGCO{7100 + FinalResultsOffering.objects.count()}",
            title="Lab Submit Course",
            active=True,
            course_type=2,
            unit="Engineering Computing",
            specialization="Software Engineering",
            branch=UtasBranch.MUSCAT,
        )
        created_by = created_by or cls.coordinator
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=created_by,
        )
        offering = FinalResultsOffering.objects.create(
            course=lab_course,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            workflow=wf,
            created_by=created_by,
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="S1",
            student_name="Student One",
            section_number="1",
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        offering.mid_exam_date = timezone.now().date()
        offering.final_exam_date = timezone.now().date()
        offering.save()
        tm = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.get())
        tm.test1_mark = Decimal("8")
        tm.final_exam_mark = Decimal("16")
        tm.exam_status = FinalResultsTheoryMark.EXAM_STATUS_TOOK_EXAM
        tm.save()
        return offering


class CoordinatorSubmitReadinessTests(CoordinatorSubmitGateFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users()

    def test_ready_when_all_sections_confirmed(self):
        offering = self._ready_offering(created_by=self.coordinator, source_cdp=self.cdp)
        self._confirm_all_sections(offering)
        result = offering_sections_ready_for_coordinator_submit(offering)
        self.assertTrue(result.ready)
        self.assertEqual(result.required_count, 1)
        self.assertEqual(result.confirmed_count, 1)
        self.assertEqual(result.blockers, [])

    def test_not_ready_when_section_draft(self):
        offering = self._ready_offering(source_cdp=self.cdp)
        result = offering_sections_ready_for_coordinator_submit(offering)
        self.assertFalse(result.ready)
        self.assertTrue(any("awaiting lecturer submission" in b for b in result.blockers))

    def test_not_ready_when_section_submitted_not_confirmed(self):
        offering = self._ready_offering(source_cdp=self.cdp)
        contribution = offering.section_contributions.get()
        contribution.status = FinalResultsSectionContribution.STATUS_SUBMITTED
        contribution.save(update_fields=["status"])
        result = offering_sections_ready_for_coordinator_submit(offering)
        self.assertFalse(result.ready)
        self.assertTrue(any("awaiting coordinator confirmation" in b for b in result.blockers))

    def test_not_ready_when_section_returned(self):
        offering = self._ready_offering(source_cdp=self.cdp)
        contribution = offering.section_contributions.get()
        contribution.status = FinalResultsSectionContribution.STATUS_RETURNED
        contribution.save(update_fields=["status"])
        result = offering_sections_ready_for_coordinator_submit(offering)
        self.assertFalse(result.ready)
        self.assertTrue(any("returned to lecturer" in b for b in result.blockers))

    def test_legacy_offering_without_sections_is_ready(self):
        offering = self._ready_offering(source_cdp=None)
        result = offering_sections_ready_for_coordinator_submit(offering)
        self.assertTrue(result.ready)


class CoordinatorSubmitPermissionTests(CoordinatorSubmitGateFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users()

    def test_coordinator_may_submit_source_cdp_offering(self):
        offering = self._offering(created_by=self.lecturer, source_cdp=self.cdp)
        self.assertTrue(user_may_submit_offering_for_approval(self.coordinator, offering))
        self.assertTrue(user_may_submit_offering_to_ac(self.coordinator, offering))

    def test_lecturer_may_not_submit_source_cdp_offering(self):
        offering = self._offering(created_by=self.lecturer, source_cdp=self.cdp)
        self.assertFalse(user_may_submit_offering_to_ac(self.lecturer, offering))

    def test_creator_not_coordinator_may_not_submit_source_cdp_offering(self):
        offering = self._offering(created_by=self.creator_not_coord, source_cdp=self.cdp)
        self.assertFalse(user_may_submit_offering_to_ac(self.creator_not_coord, offering))

    def test_legacy_created_by_may_submit(self):
        offering = self._offering(created_by=self.creator_not_coord, source_cdp=None)
        self.assertTrue(user_may_submit_offering_to_ac(self.creator_not_coord, offering))


class CoordinatorSubmitViewTests(CoordinatorSubmitGateFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users()
        cls._ac_committee()

    def test_coordinator_submits_after_sections_confirmed(self):
        offering = self._ready_offering(created_by=self.lecturer, source_cdp=self.cdp)
        self._confirm_all_sections(offering)
        self.client.login(username="cga2c_coord", password="pass-coord")
        response = self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            self._submit_post_data(),
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)
        self.assertIsNone(offering.ac_verifier_id)
        self.assertEqual(offering.lecturer_signed_by_id, self.coordinator.id)

    def test_coordinator_blocked_while_section_not_confirmed(self):
        offering = self._ready_offering(created_by=self.lecturer, source_cdp=self.cdp)
        self.client.login(username="cga2c_coord", password="pass-coord")
        response = self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            {"signature_data": _APPROVAL_SIGNATURE_DATA_URL},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)
        self.assertContains(response, "Section confirmation required before submission")

    def test_lecturer_cannot_submit_full_cga(self):
        offering = self._ready_offering(created_by=self.lecturer, source_cdp=self.cdp)
        self._confirm_all_sections(offering)
        self.client.login(username="cga2c_lec", password="pass-lec")
        response = self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            self._submit_post_data(),
        )
        self.assertEqual(response.status_code, 403)

    def test_creator_not_coordinator_cannot_submit_source_cdp_offering(self):
        offering = self._ready_offering(created_by=self.creator_not_coord, source_cdp=self.cdp)
        self._confirm_all_sections(offering)
        self.client.login(username="cga2c_creator", password="pass-creator")
        response = self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            self._submit_post_data(),
        )
        self.assertEqual(response.status_code, 403)

    def test_submit_succeeds_without_observations_or_recommendations(self):
        offering = self._ready_offering(created_by=self.creator_not_coord, source_cdp=None)
        offering.merged_report_observations = ""
        offering.merged_report_recommendations = ""
        offering.save(update_fields=["merged_report_observations", "merged_report_recommendations"])
        self.client.login(username="cga2c_creator", password="pass-creator")
        response = self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            self._submit_post_data(),
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)

    def test_offering_page_does_not_show_observations_readiness_badge(self):
        offering = self._ready_offering(created_by=self.creator_not_coord, source_cdp=None)
        offering.merged_report_observations = ""
        offering.merged_report_recommendations = ""
        offering.save(update_fields=["merged_report_observations", "merged_report_recommendations"])
        self.client.login(username="cga2c_creator", password="pass-creator")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Observations &amp; Recommendations: Incomplete")
        self.assertNotContains(response, "Observations &amp; Recommendations: Ready")

    def test_legacy_created_by_can_still_submit(self):
        offering = self._ready_offering(created_by=self.creator_not_coord, source_cdp=None)
        self.client.login(username="cga2c_creator", password="pass-creator")
        response = self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            self._submit_post_data(),
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)

    def test_submit_button_hidden_for_section_lecturer(self):
        offering = self._ready_offering(created_by=self.lecturer, source_cdp=self.cdp)
        self.client.login(username="cga2c_lec", password="pass-lec")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Sign and submit to Program Coordinator")

    def test_submit_blockers_shown_for_coordinator(self):
        offering = self._ready_offering(created_by=self.lecturer, source_cdp=self.cdp)
        self.client.login(username="cga2c_coord", password="pass-coord")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Section confirmation required before submission")
        self.assertContains(response, "awaiting lecturer submission")

    def test_submit_blocked_when_lab_incomplete(self):
        offering = self._ready_lab_offering(created_by=self.coordinator)
        self.client.login(username="cga2c_coord", password="pass-coord")
        response = self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            {"signature_data": _APPROVAL_SIGNATURE_DATA_URL},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_DRAFT)
        self.assertContains(response, "Cannot submit: missing readiness items")
        self.assertContains(response, "Lab marks")

    def test_submit_blocker_says_lab_not_theory_when_only_lab_missing(self):
        offering = self._ready_lab_offering(created_by=self.coordinator)
        self.client.login(username="cga2c_coord", password="pass-coord")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Missing: Lab marks")
        self.assertNotContains(response, "Missing: Theory marks")

    def test_submit_succeeds_when_strict_lab_readiness_complete(self):
        offering = self._ready_lab_offering(created_by=self.creator_not_coord)
        self._fill_all_lab_marks(offering)
        self.client.login(username="cga2c_creator", password="pass-creator")
        response = self.client.post(
            reverse("final_results_approval_submit_to_ac_verifier", kwargs={"pk": offering.pk}),
            self._submit_post_data(),
        )
        self.assertEqual(response.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC)

    def test_user_may_mutate_offering_unchanged(self):
        offering = self._offering(created_by=self.lecturer, source_cdp=self.cdp)
        self.assertTrue(user_may_mutate_offering(self.lecturer, offering))
        self.assertFalse(user_may_mutate_offering(self.coordinator, offering))
