"""Course Audit approved-CDP access and branch validation (CA-1)."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.models import CourseAuditRequest
from apps.course_audit.ui_helpers import audit_course_choice_dicts
from apps.workflows.models import AuditLog

User = get_user_model()


class CourseAuditCdpAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role = Role.objects.create(key="LECTURER_CA", name="Lecturer")
        cls.course = Course.objects.create(
            code="CAAU3100",
            title="Course Audit Access Course",
            active=True,
        )
        cls.owner = User.objects.create_user(
            username="caau_owner",
            email="caau.owner@example.com",
            password="pass-caau-owner",
        )
        cls.scheduled = User.objects.create_user(
            username="caau_scheduled",
            email="caau.scheduled@example.com",
            password="pass-caau-scheduled",
        )
        cls.signer = User.objects.create_user(
            username="caau_signer",
            email="caau.signer@example.com",
            password="pass-caau-signer",
        )
        cls.outsider = User.objects.create_user(
            username="caau_outsider",
            email="caau.outsider@example.com",
            password="pass-caau-outsider",
        )
        StaffProfile.objects.create(
            user=cls.owner,
            name="Owner",
            email=cls.owner.email,
            role=cls.role,
            branch="Muscat",
            unit="EECE",
        )
        StaffProfile.objects.create(
            user=cls.scheduled,
            name="Scheduled",
            email=cls.scheduled.email,
            role=cls.role,
            branch="Muscat",
            unit="EECE",
        )
        StaffProfile.objects.create(
            user=cls.signer,
            name="Signer",
            email=cls.signer.email,
            role=cls.role,
            branch="Muscat",
            unit="EECE",
        )
        StaffProfile.objects.create(
            user=cls.outsider,
            name="Outsider",
            email=cls.outsider.email,
            role=cls.role,
            branch="Muscat",
            unit="EECE",
        )
        data = default_cdp_data()
        data["clos"] = ["CLO1"]
        faculty = [
            {"name": "Owner", "email": cls.owner.email},
            {
                "name": "Scheduled",
                "email": cls.scheduled.email,
                "schedule": [{"section": "01", "days": "Mon", "time": "09:00"}],
            },
        ]
        prepared_by = [
            {
                "staff_user_id": str(cls.signer.id),
                "staff_name": "Lab Instructor",
                "branch": "Muscat",
            }
        ]
        cls.cdp_muscat = CDPDocument.objects.create(
            owner=cls.owner,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Fall",
            academic_year="2025-26",
            status="APPROVED",
            revision=1,
            branch=UtasBranch.MUSCAT,
            data={**data, "faculty": faculty, "prepared_by": prepared_by},
        )
        cls.cdp_sohar = CDPDocument.objects.create(
            owner=cls.owner,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Fall",
            academic_year="2025-26",
            status="APPROVED",
            revision=2,
            branch=UtasBranch.SOHAR,
            data={**data, "faculty": faculty, "prepared_by": prepared_by},
        )
        cls.cdp_no_branch = CDPDocument.objects.create(
            owner=cls.owner,
            course_code="CAAU3199",
            course_title="No Branch Course",
            semester="Fall",
            academic_year="2025-26",
            status="APPROVED",
            revision=1,
            branch="",
            data={**data, "faculty": faculty},
        )
        Course.objects.create(
            code="CAAU3199",
            title="No Branch Course",
            active=True,
        )

    def test_owner_can_create_from_approved_cdp_with_branch(self):
        self.client.login(username="caau_owner", password="pass-caau-owner")
        response = self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.cdp_muscat.pk},
        )
        self.assertEqual(response.status_code, 302)
        req = CourseAuditRequest.objects.get(created_by=self.owner, cdp_document=self.cdp_muscat)
        self.assertEqual(req.course.code, self.course.code)
        self.assertEqual(req.branch, UtasBranch.MUSCAT)

    def test_create_stores_branch_from_cdp_not_staff_profile(self):
        self.client.login(username="caau_owner", password="pass-caau-owner")
        self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.cdp_sohar.pk},
        )
        req = CourseAuditRequest.objects.get(created_by=self.owner, cdp_document=self.cdp_sohar)
        self.assertEqual(req.branch, UtasBranch.SOHAR)
        self.assertEqual(self.owner.staff_profile.branch, "Muscat")

    def test_list_page_shows_branch(self):
        self.client.login(username="caau_owner", password="pass-caau-owner")
        self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.cdp_muscat.pk},
        )
        response = self.client.get(reverse("course_audit_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Branch: Muscat")

    def test_detail_page_shows_branch(self):
        self.client.login(username="caau_owner", password="pass-caau-owner")
        self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.cdp_muscat.pk},
        )
        req = CourseAuditRequest.objects.get(created_by=self.owner, cdp_document=self.cdp_muscat)
        response = self.client.get(reverse("course_audit_detail", args=[req.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Branch:")
        self.assertContains(response, "Muscat")

    def test_legacy_blank_branch_request_still_loads_with_cdp_fallback_display(self):
        from apps.workflows.models import WorkflowInstance

        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course.code, "cdp_document_id": self.cdp_muscat.id},
            created_by=self.owner,
        )
        req = CourseAuditRequest.objects.create(
            workflow=wf,
            course=self.course,
            cdp_document=self.cdp_muscat,
            branch="",
            created_by=self.owner,
            status="DRAFT",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
        )
        self.assertEqual(req.branch, "")
        self.assertEqual(req.delivery_branch_display(), "Muscat")
        self.client.login(username="caau_owner", password="pass-caau-owner")
        response = self.client.get(reverse("course_audit_detail", args=[req.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Branch:")
        self.assertContains(response, "Muscat")

    def test_course_audit_created_audit_includes_cdp_and_branch(self):
        self.client.login(username="caau_owner", password="pass-caau-owner")
        self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.cdp_muscat.pk},
        )
        log = AuditLog.objects.filter(action="COURSE_AUDIT_CREATED").order_by("-id").first()
        self.assertIsNotNone(log)
        self.assertEqual(log.after.get("course"), self.course.code)
        self.assertEqual(log.after.get("cdp_document_id"), self.cdp_muscat.id)
        self.assertEqual(log.after.get("branch"), UtasBranch.MUSCAT)

    def test_approved_cdp_without_branch_is_blocked(self):
        self.client.login(username="caau_owner", password="pass-caau-owner")
        response = self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.cdp_no_branch.pk},
        )
        self.assertNotEqual(response.status_code, 302)
        self.assertIn("does not have a branch", response.content.decode())
        self.assertFalse(
            CourseAuditRequest.objects.filter(cdp_document=self.cdp_no_branch).exists()
        )

    def test_picker_label_includes_branch(self):
        muscat_row = next(
            r for r in audit_course_choice_dicts(self.owner) if r["id"] == self.cdp_muscat.id
        )
        self.assertTrue(muscat_row["label"].startswith("Muscat · "))
        sohar_row = next(
            r for r in audit_course_choice_dicts(self.owner) if r["id"] == self.cdp_sohar.id
        )
        self.assertTrue(sohar_row["label"].startswith("Sohar · "))

    def test_owner_sees_both_branch_cdps_in_picker(self):
        rows = audit_course_choice_dicts(self.owner)
        ids = {row["id"] for row in rows}
        self.assertIn(self.cdp_muscat.id, ids)
        self.assertIn(self.cdp_sohar.id, ids)

    def test_two_branch_cdps_create_distinct_audits(self):
        self.client.login(username="caau_owner", password="pass-caau-owner")
        r1 = self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.cdp_muscat.pk},
        )
        self.assertEqual(r1.status_code, 302)
        r2 = self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.cdp_sohar.pk},
        )
        self.assertEqual(r2.status_code, 302)
        self.assertEqual(
            CourseAuditRequest.objects.filter(created_by=self.owner, is_deleted=False).count(),
            2,
        )

    def test_scheduled_lecturer_cannot_create(self):
        self.client.login(username="caau_scheduled", password="pass-caau-scheduled")
        response = self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.cdp_muscat.pk},
        )
        self.assertNotEqual(response.status_code, 302)
        self.assertFalse(CourseAuditRequest.objects.filter(created_by=self.scheduled).exists())

    def test_signature_only_staff_cannot_create(self):
        self.client.login(username="caau_signer", password="pass-caau-signer")
        response = self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.cdp_muscat.pk},
        )
        self.assertNotEqual(response.status_code, 302)
        self.assertFalse(CourseAuditRequest.objects.filter(created_by=self.signer).exists())

    def test_outsider_post_tamper_denied(self):
        self.client.login(username="caau_outsider", password="pass-caau-outsider")
        response = self.client.post(
            reverse("course_audit_create"),
            {"cdp_document_id": self.cdp_muscat.pk},
        )
        self.assertNotEqual(response.status_code, 302)
        self.assertIn("not available", response.content.decode())
        self.assertFalse(CourseAuditRequest.objects.filter(created_by=self.outsider).exists())
