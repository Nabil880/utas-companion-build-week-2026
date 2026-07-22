from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.final_results.models import FinalResultsOffering, FinalResultsRosterEntry, FinalResultsTheoryMark
from apps.final_results.services import ensure_assessment_scheme, ensure_blank_mark_records_for_offering
from apps.workflows.models import WorkflowInstance

User = get_user_model()


class FinalResultsPhase2ATests(TestCase):
    def setUp(self):
        self.lecturer = User.objects.create_user(username="fr2a_lect", password="pass12345")
        self.pc = User.objects.create_user(username="fr2a_pc", password="pass12345")
        self.hou = User.objects.create_user(username="fr2a_hou", password="pass12345")
        self.other = User.objects.create_user(username="fr2a_other", password="pass12345")
        self.superuser = User.objects.create_superuser("fr2a_admin", "fr2a_admin@example.com", "pass12345")

        role_pc, _ = Role.objects.get_or_create(key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"})
        role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})

        StaffProfile.objects.create(
            user=self.lecturer,
            name="Lecturer",
            email="lect@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        StaffProfile.objects.create(
            user=self.pc,
            name="PC",
            email="pc@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            specialization="Software Engineering",
            role=role_pc,
        )
        StaffProfile.objects.create(
            user=self.hou,
            name="HOU",
            email="hou@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Engineering Computing",
            role=role_hou,
        )
        StaffProfile.objects.create(
            user=self.other,
            name="Other",
            email="other@example.com",
            branch=UtasBranch.MUSCAT,
            unit="Other Unit",
            specialization="Other",
        )

    def _offering(self) -> FinalResultsOffering:
        course = Course.objects.create(
            code=f"FR2A{FinalResultsOffering.objects.count() + 1}",
            title="Final Results 2A",
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        workflow = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=self.lecturer,
        )
        offering = FinalResultsOffering.objects.create(
            course=course,
            semester="S1",
            academic_year="2025-26",
            workflow=workflow,
            created_by=self.lecturer,
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="99S92001",
            student_name="Student One",
            section_number="1",
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        return offering

    def test_lecturer_can_save_observations_and_export_shows_values(self):
        offering = self._offering()
        self.client.login(username="fr2a_lect", password="pass12345")
        r = self.client.post(
            reverse("final_results_merged_report_metadata_update", kwargs={"pk": offering.pk}),
            {
                "form_kind": "notes",
                "merged_report_observations": "Observation note.",
                "merged_report_recommendations": "Recommendation note.",
            },
            follow=True,
        )
        self.assertEqual(r.status_code, 200)
        offering.refresh_from_db()
        self.assertEqual(offering.merged_report_observations, "Observation note.")
        self.assertEqual(offering.merged_report_recommendations, "Recommendation note.")

        export = self.client.get(reverse("final_results_export_merged_report", kwargs={"pk": offering.pk}))
        self.assertEqual(export.status_code, 200)
        self.assertContains(export, "Observation note.")
        self.assertContains(export, "Recommendation note.")

    def test_blank_notes_render_as_dash_in_export(self):
        offering = self._offering()
        self.client.login(username="fr2a_lect", password="pass12345")
        export = self.client.get(reverse("final_results_export_merged_report", kwargs={"pk": offering.pk}))
        self.assertEqual(export.status_code, 200)
        self.assertContains(export, "<p>—</p>", html=False)

    def test_readiness_badges_render_and_zero_mark_is_not_missing(self):
        offering = self._offering()
        theory = FinalResultsTheoryMark.objects.get(roster_entry=offering.roster_entries.first())
        theory.test1_mark = Decimal("0")
        theory.mid_mark = Decimal("0")
        theory.test2_mark = Decimal("0")
        theory.final_exam_mark = Decimal("0")
        theory.save()
        offering.mid_exam_date = None
        offering.final_exam_date = None
        offering.save(update_fields=["mid_exam_date", "final_exam_date"])

        self.client.login(username="fr2a_lect", password="pass12345")
        page = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Theory marks: Ready")
        self.assertContains(page, "Examination dates: Incomplete")
        self.assertContains(page, "Student Marks Report totals: Ready")
        self.assertContains(page, "Final totals &amp; grades: Ready")
        # CGA-R3B: Observations & Recommendations is no longer a readiness item.
        self.assertNotContains(page, "Observations &amp; Recommendations: Incomplete")
        self.assertNotContains(page, "Observations &amp; Recommendations: Ready")

    def test_pc_and_hou_have_scoped_read_only_access(self):
        offering = self._offering()
        self.client.login(username="fr2a_pc", password="pass12345")
        pc_page = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(pc_page.status_code, 200)
        self.assertNotContains(pc_page, "Enter theory marks")
        self.assertNotContains(pc_page, "Save exam dates")
        # CGA-R3: Observations & Recommendations is no longer displayed on the offering page.
        self.assertNotContains(pc_page, "OBSERVATIONS &amp; RECOMMENDATIONS")
        self.assertContains(pc_page, "Student Marks Report")

        self.client.login(username="fr2a_hou", password="pass12345")
        hou_page = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(hou_page.status_code, 200)
        self.assertNotContains(hou_page, "Enter theory marks")

    def test_pc_and_hou_cannot_post_mutations(self):
        offering = self._offering()
        self.client.login(username="fr2a_pc", password="pass12345")
        r_notes = self.client.post(
            reverse("final_results_merged_report_metadata_update", kwargs={"pk": offering.pk}),
            {"form_kind": "notes", "merged_report_observations": "x", "merged_report_recommendations": "y"},
        )
        self.assertEqual(r_notes.status_code, 403)
        r_dates = self.client.post(
            reverse("final_results_report_metadata_update", kwargs={"pk": offering.pk}),
            {"mid_exam_date": "2026-02-01", "final_exam_date": "2026-05-01"},
        )
        self.assertEqual(r_dates.status_code, 403)

    def test_unrelated_staff_and_superuser_cannot_view_when_not_owner(self):
        offering = self._offering()
        self.client.login(username="fr2a_other", password="pass12345")
        self.assertEqual(
            self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk})).status_code,
            403,
        )
        self.client.login(username="fr2a_admin", password="pass12345")
        self.assertEqual(
            self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk})).status_code,
            403,
        )
