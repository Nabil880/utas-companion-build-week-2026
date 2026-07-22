"""
CDP create flow: upload/import is superuser-only (UI + server-side).
H1E: normal users create only via current-term Course Coordinator assignment.
"""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence, Course
from apps.cdp_builder.models import CDPDocument
from apps.course_workspace.models import CourseStaffAssignment
from apps.course_workspace.services import assign_course_staff, create_or_get_course_offering
from tests.cdp_test_helpers import ensure_cdp_creator_staff_profile

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


class CDPCreateUploadRestrictionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(
            code="CDPTEST1",
            title="Restriction test course",
            department=DEPT,
            unit=UNIT,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        today = timezone.localdate()
        cls.term, _ = AcademicTermSequence.objects.get_or_create(
            term_label="2026 Spring",
            defaults={
                "year": 2026,
                "term_code": AcademicTermSequence.TERM_SPRING,
                "semester_number": 69,
                "sort_order": 69,
                "is_active": True,
            },
        )
        AcademicTermSequence.objects.exclude(pk=cls.term.pk).update(
            start_date=None, end_date=None
        )
        cls.term.start_date = today - timedelta(days=14)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.is_active = True
        cls.term.save(update_fields=["start_date", "end_date", "is_active"])

    def setUp(self):
        self.normal = User.objects.create_user(
            username="cdp_normal",
            email="cdp_normal@example.com",
            password="pass-cdp-normal",
        )
        ensure_cdp_creator_staff_profile(self.normal)
        self.super = User.objects.create_superuser(
            username="cdp_super",
            email="cdp_super@example.com",
            password="pass-cdp-super",
        )
        self.offering, _ = create_or_get_course_offering(
            course=self.course,
            term=self.term,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            department=DEPT,
            specialization=SPEC,
            actor=self.super,
        )
        assign_course_staff(
            offering=self.offering,
            staff_profile=self.normal.staff_profile,
            role=CourseStaffAssignment.Role.COORDINATOR,
            actor=self.super,
        )

    def test_normal_user_new_cdp_page_has_no_upload_field(self):
        self.client.login(username="cdp_normal", password="pass-cdp-normal")
        response = self.client.get(reverse("cdp_new"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "id_cdp_doc")

    def test_superuser_new_cdp_page_shows_upload_option(self):
        self.client.login(username="cdp_super", password="pass-cdp-super")
        response = self.client.get(reverse("cdp_new"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "id_cdp_doc")
        self.assertContains(response, "administrator only", html=False)

    def test_normal_user_multipart_upload_rejected_with_403(self):
        self.client.login(username="cdp_normal", password="pass-cdp-normal")
        upload = SimpleUploadedFile(
            "fake.docx",
            b"not a real docx",
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        response = self.client.post(
            reverse("cdp_new"),
            {"offering_id": str(self.offering.pk), "cdp_doc": upload},
        )
        self.assertEqual(response.status_code, 403)

    def test_normal_user_course_selection_creates_draft(self):
        self.client.login(username="cdp_normal", password="pass-cdp-normal")
        response = self.client.post(
            reverse("cdp_new"), {"offering_id": str(self.offering.pk)}
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/cdp/", response.url)
        doc = CDPDocument.objects.get(owner=self.normal)
        self.assertEqual(doc.course_code, self.course.code)
        self.assertEqual(doc.status, "DRAFT")
        self.assertEqual(doc.data.get("semester_term"), "Spring")
        self.assertEqual(doc.academic_year, "2025-26")
