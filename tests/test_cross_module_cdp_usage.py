"""Exam Moderation and Course Audit cross-module CDP usage (Phase 2B)."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.models import CourseAuditRequest
from apps.exam_moderation.models import ExamModerationRequest

User = get_user_model()


class CrossModuleCdpUsageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = Course.objects.create(
            code="XMOD4400",
            title="Cross Module Course",
            active=True,
        )
        cls.owner = User.objects.create_user(
            username="xmod_owner",
            email="xmod.owner@example.com",
            password="pass-xmod-owner",
        )
        cls.scheduled = User.objects.create_user(
            username="xmod_scheduled",
            email="xmod.scheduled@example.com",
            password="pass-xmod-scheduled",
        )
        cls.signer = User.objects.create_user(
            username="xmod_signer",
            email="xmod.signer@example.com",
            password="pass-xmod-signer",
        )
        cls.outsider = User.objects.create_user(
            username="xmod_outsider",
            email="xmod.outsider@example.com",
            password="pass-xmod-outsider",
        )
        cls.data = default_cdp_data()
        cls.data["clos"] = ["CLO1"]
        cls.approved_doc = CDPDocument.objects.create(
            owner=cls.owner,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            branch=UtasBranch.MUSCAT,
            data={
                **cls.data,
                "faculty": [
                    {"name": "Owner", "email": cls.owner.email},
                    {
                        "name": "Scheduled",
                        "email": cls.scheduled.email,
                        "schedule": [{"section": "01", "days": "Mon", "time": "09:00"}],
                    },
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

    # --- Exam Moderation ---

    def test_exam_moderation_owner_can_create_from_own_approved_cdp(self):
        self.client.login(username="xmod_owner", password="pass-xmod-owner")
        response = self.client.post(
            reverse("exam_moderation_new"),
            {
                "source_approved_cdp": self.approved_doc.pk,
                "number_of_students_enrolled": 20,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ExamModerationRequest.objects.filter(created_by=self.owner).exists())

    def test_exam_moderation_scheduled_faculty_cannot_use_cdp(self):
        self.client.login(username="xmod_scheduled", password="pass-xmod-scheduled")
        response = self.client.post(
            reverse("exam_moderation_new"),
            {
                "source_approved_cdp": self.approved_doc.pk,
                "number_of_students_enrolled": 20,
            },
        )
        self.assertNotEqual(response.status_code, 302)
        self.assertFalse(ExamModerationRequest.objects.filter(created_by=self.scheduled).exists())

    def test_exam_moderation_signature_staff_cannot_use_cdp(self):
        self.client.login(username="xmod_signer", password="pass-xmod-signer")
        response = self.client.post(
            reverse("exam_moderation_new"),
            {
                "source_approved_cdp": self.approved_doc.pk,
                "number_of_students_enrolled": 20,
            },
        )
        self.assertNotEqual(response.status_code, 302)
        self.assertFalse(ExamModerationRequest.objects.filter(created_by=self.signer).exists())

    def test_exam_moderation_outsider_cannot_use_cdp(self):
        self.client.login(username="xmod_outsider", password="pass-xmod-outsider")
        response = self.client.post(
            reverse("exam_moderation_new"),
            {
                "source_approved_cdp": self.approved_doc.pk,
                "number_of_students_enrolled": 20,
            },
        )
        self.assertNotEqual(response.status_code, 302)

    # --- Course Audit ---

    def test_course_audit_owner_can_create_from_own_approved_cdp(self):
        role = Role.objects.create(key="LECTURER", name="Lecturer")
        StaffProfile.objects.create(
            user=self.owner,
            name="Owner",
            email=self.owner.email,
            role=role,
            branch="Muscat",
            unit="EECE",
        )
        self.client.login(username="xmod_owner", password="pass-xmod-owner")
        response = self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.approved_doc.pk},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(CourseAuditRequest.objects.filter(created_by=self.owner).exists())

    def test_course_audit_scheduled_faculty_cannot_use_cdp(self):
        role = Role.objects.create(key="LECTURER2", name="Lecturer")
        StaffProfile.objects.create(
            user=self.scheduled,
            name="Scheduled",
            email=self.scheduled.email,
            role=role,
            branch="Muscat",
            unit="EECE",
        )
        self.client.login(username="xmod_scheduled", password="pass-xmod-scheduled")
        response = self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.approved_doc.pk},
        )
        self.assertNotEqual(response.status_code, 302)
        self.assertFalse(CourseAuditRequest.objects.filter(created_by=self.scheduled).exists())

    def test_course_audit_signature_staff_cannot_use_cdp(self):
        role = Role.objects.create(key="LECTURER3", name="Lecturer")
        StaffProfile.objects.create(
            user=self.signer,
            name="Signer",
            email=self.signer.email,
            role=role,
            branch="Muscat",
            unit="EECE",
        )
        self.client.login(username="xmod_signer", password="pass-xmod-signer")
        response = self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.approved_doc.pk},
        )
        self.assertNotEqual(response.status_code, 302)
        self.assertFalse(CourseAuditRequest.objects.filter(created_by=self.signer).exists())

    def test_course_audit_outsider_cannot_use_cdp(self):
        role = Role.objects.create(key="LECTURER4", name="Lecturer")
        StaffProfile.objects.create(
            user=self.outsider,
            name="Outsider",
            email=self.outsider.email,
            role=role,
            branch="Muscat",
            unit="EECE",
        )
        self.client.login(username="xmod_outsider", password="pass-xmod-outsider")
        response = self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.approved_doc.pk},
        )
        self.assertNotEqual(response.status_code, 302)
