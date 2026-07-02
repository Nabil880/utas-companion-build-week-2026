"""Course Grade Analysis cross-module CDP usage (Phase 2B)."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.accounts.utas_branches import UtasBranch
from apps.final_results.models import FinalResultsOffering

User = get_user_model()


class FinalResultsCdpAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(
            code="EGCO4300",
            title="CGA CDP Access Course",
            active=True,
        )
        cls.owner = User.objects.create_user(
            username="cga_cdp_owner",
            email="cga.owner@example.com",
            password="pass-cga-owner",
        )
        cls.scheduled = User.objects.create_user(
            username="cga_scheduled",
            email="cga.scheduled@example.com",
            password="pass-cga-scheduled",
        )
        cls.signer = User.objects.create_user(
            username="cga_signer",
            email="cga.signer@example.com",
            password="pass-cga-signer",
        )
        cls.faculty_no_schedule = User.objects.create_user(
            username="cga_faculty_nosched",
            email="cga.noschedule@example.com",
            password="pass-cga-nosched",
        )
        cls.outsider = User.objects.create_user(
            username="cga_outsider",
            email="cga.outsider@example.com",
            password="pass-cga-outsider",
        )
        cls.approved_doc = CDPDocument.objects.create(
            owner=cls.owner,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={
                "semester_term": "Spring",
                "faculty": [
                    {"name": "Owner", "email": cls.owner.email},
                    {
                        "name": "Scheduled",
                        "email": cls.scheduled.email,
                        "schedule": [{"section": "01", "days": "Sun/Tue", "time": "10:00"}],
                    },
                    {"name": "No Schedule", "email": cls.faculty_no_schedule.email},
                ],
                "prepared_by": [
                    {
                        "staff_user_id": str(cls.signer.id),
                        "staff_name": "Lab Instructor",
                        "branch": "Muscat",
                    }
                ],
            },
        )

    def test_owner_can_start_cga_from_approved_cdp(self):
        self.client.login(username="cga_cdp_owner", password="pass-cga-owner")
        response = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.approved_doc.pk},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            FinalResultsOffering.objects.filter(course=self.course, created_by=self.owner).exists()
        )

    def test_scheduled_lecturer_can_start_cga_from_approved_cdp(self):
        self.client.login(username="cga_scheduled", password="pass-cga-scheduled")
        response = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.approved_doc.pk},
        )
        self.assertEqual(response.status_code, 302)
        offering = FinalResultsOffering.objects.get(course=self.course, created_by=self.scheduled)
        self.assertEqual(offering.semester, "Spring")
        self.assertEqual(offering.academic_year, "2025-26")

    def test_scheduled_lecturer_sees_cdp_in_picker(self):
        self.client.login(username="cga_scheduled", password="pass-cga-scheduled")
        response = self.client.get(reverse("final_results_offering_new"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.course.code)

    def test_signature_staff_cannot_start_cga(self):
        self.client.login(username="cga_signer", password="pass-cga-signer")
        response = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.approved_doc.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(FinalResultsOffering.objects.filter(created_by=self.signer).exists())

    def test_signature_staff_not_in_cga_picker(self):
        self.client.login(username="cga_signer", password="pass-cga-signer")
        response = self.client.get(reverse("final_results_offering_new"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.course.code)

    def test_faculty_without_schedule_cannot_start_cga(self):
        self.client.login(username="cga_faculty_nosched", password="pass-cga-nosched")
        response = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.approved_doc.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "not one of the available choices")
        self.assertFalse(FinalResultsOffering.objects.filter(created_by=self.faculty_no_schedule).exists())

    def test_outsider_cannot_post_unauthorized_cdp_id(self):
        self.client.login(username="cga_outsider", password="pass-cga-outsider")
        response = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.approved_doc.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Please select one approved CDP you may use for Course Grade Analysis.")
        self.assertFalse(FinalResultsOffering.objects.filter(created_by=self.outsider).exists())

    def test_owner_still_sees_cdp_in_picker(self):
        self.client.login(username="cga_cdp_owner", password="pass-cga-owner")
        response = self.client.get(reverse("final_results_offering_new"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.course.code)
