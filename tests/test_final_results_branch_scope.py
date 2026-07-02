"""Course Grade Analysis branch-scoped offering identity (Phase CGA-1)."""

from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Committee, CommitteeMembership, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.final_results.branch_backfill import propose_offering_branch_backfill
from apps.final_results.models import FinalResultsOffering
from apps.final_results.reporting import _matching_approved_cdp
from apps.final_results.services import (
    get_assessment_committee_verifiers_for_offering,
    offering_delivery_branch,
)
from apps.workflows.models import WorkflowInstance

User = get_user_model()


class FinalResultsBranchScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(
            code="EGCO4400",
            title="Branch Scope Course",
            active=True,
            branch=UtasBranch.SOHAR,
            unit="Engineering Computing",
        )
        cls.owner = User.objects.create_user(
            username="cga_branch_owner",
            email="cga.branch.owner@example.com",
            password="pass-branch-owner",
        )
        cls.scheduled = User.objects.create_user(
            username="cga_branch_sched",
            email="cga.branch.sched@example.com",
            password="pass-branch-sched",
        )
        StaffProfile.objects.create(
            user=cls.owner,
            name="Branch Owner",
            email=cls.owner.email,
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
        )
        cls.cdp_muscat = CDPDocument.objects.create(
            owner=cls.owner,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={
                "faculty": [
                    {
                        "name": "Scheduled",
                        "email": cls.scheduled.email,
                        "schedule": [{"section": "01", "days": "Sun/Tue", "time": "10:00"}],
                    }
                ],
            },
        )
        cls.cdp_sohar = CDPDocument.objects.create(
            owner=cls.owner,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.SOHAR,
            status="APPROVED",
            data={},
        )

    def test_cdp_created_offering_stores_branch_and_source_cdp(self):
        self.client.login(username="cga_branch_owner", password="pass-branch-owner")
        response = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.cdp_muscat.pk},
        )
        self.assertEqual(response.status_code, 302)
        offering = FinalResultsOffering.objects.get(source_cdp=self.cdp_muscat)
        self.assertEqual(offering.branch, UtasBranch.MUSCAT)
        self.assertEqual(offering.source_cdp_id, self.cdp_muscat.pk)
        self.assertNotEqual(offering.branch, self.course.branch)

    def test_same_course_term_allowed_in_different_branches(self):
        self.client.login(username="cga_branch_owner", password="pass-branch-owner")
        r1 = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.cdp_muscat.pk},
        )
        self.assertEqual(r1.status_code, 302)
        r2 = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.cdp_sohar.pk},
        )
        self.assertEqual(r2.status_code, 302)
        self.assertEqual(
            FinalResultsOffering.objects.filter(
                course=self.course,
                semester="Spring",
                academic_year="2025-26",
            ).count(),
            2,
        )

    def test_duplicate_blocked_within_same_branch(self):
        self.client.login(username="cga_branch_owner", password="pass-branch-owner")
        self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.cdp_muscat.pk},
        )
        response = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.cdp_muscat.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already exists")
        self.assertEqual(
            FinalResultsOffering.objects.filter(
                course=self.course,
                semester="Spring",
                academic_year="2025-26",
                branch=UtasBranch.MUSCAT,
            ).count(),
            1,
        )

    def test_cdp_without_branch_rejected(self):
        doc = CDPDocument.objects.create(
            owner=self.owner,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="Spring",
            academic_year="2025-26",
            branch="",
            status="APPROVED",
            data={
                "faculty": [
                    {
                        "name": "Scheduled",
                        "email": self.scheduled.email,
                        "schedule": [{"section": "02", "days": "Mon", "time": "09:00"}],
                    }
                ],
            },
        )
        self.client.login(username="cga_branch_sched", password="pass-branch-sched")
        response = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": doc.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "does not have a delivery branch")
        self.assertFalse(FinalResultsOffering.objects.filter(source_cdp=doc).exists())

    def test_matching_approved_cdp_respects_offering_branch(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        offering = FinalResultsOffering.objects.create(
            course=self.course,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.SOHAR,
            source_cdp=self.cdp_sohar,
            workflow=wf,
            created_by=self.owner,
        )
        matched = _matching_approved_cdp(offering)
        self.assertEqual(matched.pk, self.cdp_sohar.pk)

    def test_ac_verifier_lookup_prefers_offering_branch(self):
        ac_user = User.objects.create_user(username="cga_ac_sohar", email="ac.sohar@example.com", password="pw")
        ac_profile = StaffProfile.objects.create(
            user=ac_user,
            name="AC Sohar",
            email=ac_user.email,
            branch=UtasBranch.SOHAR,
            unit="Engineering Computing",
        )
        Committee.objects.create(
            name="Assessment Committee",
            scope_level="UNIT",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            active=True,
            created_by=self.owner,
        )
        sohar_committee = Committee.objects.create(
            name="Assessment Committee",
            scope_level="UNIT",
            branch=UtasBranch.SOHAR,
            unit="Engineering Computing",
            active=True,
            created_by=self.owner,
        )
        CommitteeMembership.objects.create(
            committee=sohar_committee,
            staff_profile=ac_profile,
            role="MEMBER",
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        offering = FinalResultsOffering.objects.create(
            course=self.course,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.SOHAR,
            source_cdp=self.cdp_sohar,
            workflow=wf,
            created_by=self.owner,
        )
        self.assertEqual(offering_delivery_branch(offering), UtasBranch.SOHAR)
        verifiers = get_assessment_committee_verifiers_for_offering(offering)
        self.assertEqual(len(verifiers), 1)
        self.assertEqual(verifiers[0].pk, ac_profile.pk)

    def test_backfill_dry_run_proposes_creator_profile(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        offering = FinalResultsOffering.objects.create(
            course=self.course,
            semester="Fall",
            academic_year="2024-25",
            workflow=wf,
            created_by=self.owner,
        )
        branch, _, reason = propose_offering_branch_backfill(offering)
        self.assertEqual(branch, UtasBranch.MUSCAT)
        self.assertEqual(reason, "creator_staff_profile")

        out = StringIO()
        call_command("report_final_results_offering_branch_backfill", stdout=out)
        self.assertIn("Would set", out.getvalue())
        offering.refresh_from_db()
        self.assertEqual(offering.branch, "")

    def test_backfill_apply_sets_branch_from_matched_cdp(self):
        cdp_fall = CDPDocument.objects.create(
            owner=self.owner,
            course_code=self.course.code,
            course_title=self.course.title,
            semester="Fall",
            academic_year="2024-25",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={},
        )
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        offering = FinalResultsOffering.objects.create(
            course=self.course,
            semester="Fall",
            academic_year="2024-25",
            workflow=wf,
            created_by=self.owner,
        )
        out = StringIO()
        call_command("report_final_results_offering_branch_backfill", "--apply", stdout=out)
        offering.refresh_from_db()
        self.assertEqual(offering.branch, UtasBranch.MUSCAT)
        self.assertEqual(offering.source_cdp_id, cdp_fall.pk)
