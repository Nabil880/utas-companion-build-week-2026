"""
Exam moderation creation: staff may only use own approved CDPs; superusers keep catalog/upload.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.catalog.models import Course
from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.models import CDPDocument
from apps.exam_moderation.models import ExamModerationRequest

User = get_user_model()


class ExamModerationCreateSourceRestrictionTests(TestCase):
    def setUp(self):
        self.course = Course.objects.create(
            code="EMOD1",
            title="Exam Mod Course",
            credit_hours=3,
            active=True,
        )
        self.staff = User.objects.create_user(
            username="em_staff",
            email="em_staff@example.com",
            password="pw-em-staff",
        )
        self.other = User.objects.create_user(
            username="em_other",
            email="em_other@example.com",
            password="pw-em-other",
        )
        self.superuser = User.objects.create_superuser(
            username="em_su",
            email="em_su@example.com",
            password="pw-em-su",
        )
        data = default_cdp_data()
        data["clos"] = ["CLO1 text", "CLO2 text"]
        self.cdp_approved_own = CDPDocument.objects.create(
            owner=self.staff,
            course_code="EMOD1",
            course_title="Exam Mod Course",
            semester="Fall",
            academic_year="2025-26",
            status="APPROVED",
            revision=1,
            data=data,
        )
        self.cdp_approved_other = CDPDocument.objects.create(
            owner=self.other,
            course_code="EMOD1",
            course_title="Exam Mod Course",
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            revision=2,
            data=data,
        )
        self.cdp_draft_own = CDPDocument.objects.create(
            owner=self.staff,
            course_code="EMOD1",
            course_title="Exam Mod Course",
            semester="Fall",
            academic_year="2026-27",
            status="DRAFT",
            revision=1,
            data=data,
        )

    def test_superuser_new_page_shows_catalog_and_upload(self):
        self.client.login(username="em_su", password="pw-em-su")
        r = self.client.get(reverse("exam_moderation_new"))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn("Select from course catalog", html)
        self.assertIn("Upload CDP document", html)
        self.assertNotIn("source_approved_cdp", html)

    def test_staff_new_page_hides_catalog_upload_shows_only_approved_cdp(self):
        self.client.login(username="em_staff", password="pw-em-staff")
        r = self.client.get(reverse("exam_moderation_new"))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertNotIn("Select from course catalog", html)
        self.assertNotIn("name=\"cdp_file\"", html)
        self.assertIn("Approved CDP", html)
        self.assertIn("EMOD1", html)

    def test_staff_create_from_own_approved_cdp(self):
        self.client.login(username="em_staff", password="pw-em-staff")
        r = self.client.post(
            reverse("exam_moderation_new"),
            {
                "source_approved_cdp": self.cdp_approved_own.pk,
                "number_of_students_enrolled": 18,
            },
            follow=False,
        )
        self.assertEqual(r.status_code, 302)
        req = ExamModerationRequest.objects.order_by("-id").first()
        self.assertIsNotNone(req)
        self.assertEqual(req.source_type, "APPROVED_CDP")
        self.assertEqual(req.course_code, "EMOD1")
        self.assertEqual(req.created_by_id, self.staff.id)
        clo = req.clos.first()
        self.assertIsNotNone(clo)
        self.assertIn("CLO1", clo.clo_text)

    def test_staff_cannot_post_catalog_path(self):
        self.client.login(username="em_staff", password="pw-em-staff")
        r = self.client.post(
            reverse("exam_moderation_new"),
            {
                "source_type": "COURSE_DB",
                "source_course": self.course.pk,
                "number_of_students_enrolled": 18,
            },
            follow=False,
        )
        self.assertNotEqual(r.status_code, 302)
        self.assertFalse(
            ExamModerationRequest.objects.filter(created_by=self.staff).exists()
        )

    def test_staff_cannot_use_other_users_approved_cdp(self):
        self.client.login(username="em_staff", password="pw-em-staff")
        r = self.client.post(
            reverse("exam_moderation_new"),
            {
                "source_approved_cdp": self.cdp_approved_other.pk,
                "number_of_students_enrolled": 18,
            },
            follow=False,
        )
        self.assertNotEqual(r.status_code, 302)
        self.assertFalse(
            ExamModerationRequest.objects.filter(created_by=self.staff).exists()
        )

    def test_staff_cannot_select_unapproved_cdp(self):
        self.client.login(username="em_staff", password="pw-em-staff")
        r = self.client.post(
            reverse("exam_moderation_new"),
            {
                "source_approved_cdp": self.cdp_draft_own.pk,
                "number_of_students_enrolled": 18,
            },
            follow=False,
        )
        self.assertNotEqual(r.status_code, 302)

    def test_superuser_create_from_catalog_still_works(self):
        self.client.login(username="em_su", password="pw-em-su")
        r = self.client.post(
            reverse("exam_moderation_new"),
            {
                "source_type": "COURSE_DB",
                "source_course": self.course.pk,
                "number_of_students_enrolled": 18,
            },
            follow=False,
        )
        self.assertEqual(r.status_code, 302)
        req = ExamModerationRequest.objects.order_by("-id").first()
        self.assertEqual(req.source_type, "COURSE_DB")
        self.assertEqual(req.source_course_id, self.course.id)
