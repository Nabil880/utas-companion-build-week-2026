from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.final_results.models import FinalResultsOffering

User = get_user_model()


class CdpFacultyAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(
            code="EGCO4999",
            title="Faculty Access Course",
            active=True,
        )
        cls.owner = User.objects.create_user(
            username="cdp_owner_faculty",
            email="owner.faculty@example.com",
            password="pass-owner-faculty",
        )
        cls.faculty = User.objects.create_user(
            username="cdp_faculty_only",
            email="faculty.only@example.com",
            password="pass-faculty-only",
        )
        cls.outsider = User.objects.create_user(
            username="cdp_outsider",
            email="outsider@example.com",
            password="pass-outsider",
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
                "faculty": [
                    {"name": "Owner Faculty", "email": cls.owner.email},
                    {
                        "name": "Second Faculty",
                        "email": cls.faculty.email,
                        "schedule": [{"section": "01", "days": "Sun/Tue", "time": "10:00"}],
                    },
                ]
            },
        )

    def test_owner_sees_approved_cdp_once_even_if_also_listed_in_faculty(self):
        self.client.login(username="cdp_owner_faculty", password="pass-owner-faculty")
        response = self.client.get(reverse("cdp_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.course.code, count=1)
        self.assertContains(response, reverse("cdp_edit", args=[self.approved_doc.id]))

    def test_faculty_listed_non_owner_sees_preview_only_cdp_in_list(self):
        self.client.login(username="cdp_faculty_only", password="pass-faculty-only")
        response = self.client.get(reverse("cdp_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.course.code, count=1)
        self.assertContains(response, reverse("cdp_preview", args=[self.approved_doc.id]))
        self.assertContains(response, "View only")
        self.assertNotContains(response, reverse("cdp_edit", args=[self.approved_doc.id]))

    def test_faculty_listed_non_owner_may_open_approved_preview(self):
        self.client.login(username="cdp_faculty_only", password="pass-faculty-only")
        response = self.client.get(reverse("cdp_preview", args=[self.approved_doc.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.course.title)

    def test_outsider_does_not_see_or_open_approved_cdp(self):
        self.client.login(username="cdp_outsider", password="pass-outsider")
        response = self.client.get(reverse("cdp_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.course.code)
        preview_response = self.client.get(reverse("cdp_preview", args=[self.approved_doc.id]))
        self.assertEqual(preview_response.status_code, 404)

    def test_faculty_listed_non_owner_can_start_final_results_from_approved_cdp(self):
        self.client.login(username="cdp_faculty_only", password="pass-faculty-only")
        get_response = self.client.get(reverse("final_results_offering_new"))
        self.assertEqual(get_response.status_code, 200)
        self.assertContains(get_response, self.course.code)
        self.assertContains(
            get_response,
            "Approved CDPs you own or are assigned to teach (with schedule/section) appear here.",
        )

        post_response = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.approved_doc.pk},
        )
        self.assertEqual(post_response.status_code, 302)
        offering = FinalResultsOffering.objects.get(course=self.course, created_by=self.faculty)
        self.assertEqual(offering.semester, "Spring")
        self.assertEqual(offering.academic_year, "2025-26")
        self.assertEqual(offering.branch, UtasBranch.MUSCAT)
        self.assertEqual(offering.source_cdp_id, self.approved_doc.pk)

    def test_outsider_cannot_start_final_results_from_unlisted_approved_cdp(self):
        self.client.login(username="cdp_outsider", password="pass-outsider")
        response = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.approved_doc.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Please select one approved CDP you may use for Course Grade Analysis.")
        self.assertContains(response, "Select a valid choice. That choice is not one of the available choices.")
        self.assertFalse(FinalResultsOffering.objects.filter(course=self.course, created_by=self.outsider).exists())
