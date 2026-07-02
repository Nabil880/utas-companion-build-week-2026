import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Committee, CommitteeMembership, Role, StaffProfile
from apps.accounts.role_policy import can_manage_department_resources
from apps.accounts.utas_branches import UtasBranch
from apps.dashboard.audit_scope import get_audit_logs_for_user
from apps.department_resources.models import (
    DepartmentResourceDocument,
    DepartmentResourceSection,
)
from apps.workflows.models import AuditLog

User = get_user_model()
TEST_MEDIA_ROOT = tempfile.mkdtemp(prefix="dept-resources-test-")


@override_settings(MEDIA_ROOT=TEST_MEDIA_ROOT)
class DepartmentResourcesTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        # best-effort cleanup for uploaded test files
        try:
            shutil.rmtree(TEST_MEDIA_ROOT, ignore_errors=True)
        except Exception:
            pass

    @classmethod
    def setUpTestData(cls):
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_lecturer, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer"})

        cls.superuser = User.objects.create_superuser(
            username="deptres_super",
            email="deptres_super@example.com",
            password="deptres-pass",
        )
        cls.hod_user = User.objects.create_user(
            username="deptres_hod",
            email="deptres_hod@example.com",
            password="deptres-pass",
        )
        cls.hou_user = User.objects.create_user(
            username="deptres_hou",
            email="deptres_hou@example.com",
            password="deptres-pass",
        )
        cls.qa_head_user = User.objects.create_user(
            username="deptres_qa_head",
            email="deptres_qa_head@example.com",
            password="deptres-pass",
        )
        cls.qa_member_user = User.objects.create_user(
            username="deptres_qa_member",
            email="deptres_qa_member@example.com",
            password="deptres-pass",
        )
        cls.normal_user = User.objects.create_user(
            username="deptres_normal",
            email="deptres_normal@example.com",
            password="deptres-pass",
        )

        cls.hod_profile = StaffProfile.objects.create(
            user=cls.hod_user,
            name="HOD User",
            email=cls.hod_user.email,
            role=cls.role_hod,
            branch="Muscat",
            department="Engineering & Technology",
        )
        cls.hou_profile = StaffProfile.objects.create(
            user=cls.hou_user,
            name="HOU User",
            email=cls.hou_user.email,
            role=cls.role_hou,
            branch="Muscat",
            unit="EECE",
        )
        cls.qa_head_profile = StaffProfile.objects.create(
            user=cls.qa_head_user,
            name="QA Head User",
            email=cls.qa_head_user.email,
            role=cls.role_lecturer,
            branch="Muscat",
            department="Engineering & Technology",
        )
        cls.qa_member_profile = StaffProfile.objects.create(
            user=cls.qa_member_user,
            name="QA Member User",
            email=cls.qa_member_user.email,
            role=cls.role_lecturer,
            branch="Muscat",
            department="Engineering & Technology",
        )
        cls.normal_profile = StaffProfile.objects.create(
            user=cls.normal_user,
            name="Normal User",
            email=cls.normal_user.email,
            role=cls.role_lecturer,
            branch="Muscat",
            department="Engineering & Technology",
        )

        cls.qa_committee = Committee.objects.create(
            name="Quality Assurance",
            scope_level="DEPARTMENT",
            branch="Muscat",
            unit="",
            department="Engineering & Technology",
            active=True,
        )
        CommitteeMembership.objects.create(
            committee=cls.qa_committee,
            staff_profile=cls.qa_head_profile,
            role="HEAD",
        )
        CommitteeMembership.objects.create(
            committee=cls.qa_committee,
            staff_profile=cls.qa_member_profile,
            role="MEMBER",
        )

        cls.section = DepartmentResourceSection.objects.create(
            title="Forms",
            description="Official forms",
            branch=UtasBranch.MUSCAT,
            sort_order=1,
            is_active=True,
            created_by=cls.hod_user,
        )
        cls.active_document = DepartmentResourceDocument.objects.create(
            section=cls.section,
            title="Staff Leave Form",
            description="Leave form template",
            file=SimpleUploadedFile("leave-form.docx", b"active-content"),
            original_filename="leave-form.docx",
            uploaded_by=cls.hod_user,
            sort_order=1,
            is_active=True,
        )
        cls.inactive_document = DepartmentResourceDocument.objects.create(
            section=cls.section,
            title="Archived Guideline",
            description="Old guideline",
            file=SimpleUploadedFile("archived.pdf", b"inactive-content"),
            original_filename="archived.pdf",
            uploaded_by=cls.hod_user,
            sort_order=2,
            is_active=False,
        )

    def login(self, user):
        self.client.login(username=user.username, password="deptres-pass")

    # Permission helper tests
    def test_can_manage_department_resources_superuser(self):
        self.assertTrue(can_manage_department_resources(self.superuser))

    def test_can_manage_department_resources_hod(self):
        self.assertTrue(can_manage_department_resources(self.hod_user))

    def test_can_manage_department_resources_hou(self):
        self.assertTrue(can_manage_department_resources(self.hou_user))

    def test_can_manage_department_resources_qa_head(self):
        self.assertTrue(can_manage_department_resources(self.qa_head_user))

    def test_can_manage_department_resources_normal_staff_false(self):
        self.assertFalse(can_manage_department_resources(self.normal_user))

    def test_can_manage_department_resources_qa_member_not_head_false(self):
        self.assertFalse(can_manage_department_resources(self.qa_member_user))

    def test_no_qa_committee_hod_hou_superuser_still_manage_normal_false(self):
        self.qa_committee.delete()
        self.assertTrue(can_manage_department_resources(self.superuser))
        self.assertTrue(can_manage_department_resources(self.hod_user))
        self.assertTrue(can_manage_department_resources(self.hou_user))
        self.assertFalse(can_manage_department_resources(self.normal_user))

    # Dashboard card tests
    def test_dashboard_card_visible_for_normal_staff_without_manage_button(self):
        self.login(self.normal_user)
        response = self.client.get(reverse("dashboard_home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Department Resources")
        self.assertContains(response, "View resources")
        self.assertNotContains(response, "Manage resources")

    def test_dashboard_manage_button_visible_for_hod_hou_qa_head_superuser(self):
        for user in (self.hod_user, self.hou_user, self.qa_head_user, self.superuser):
            with self.subTest(user=user.username):
                self.login(user)
                response = self.client.get(reverse("dashboard_home"))
                self.assertContains(response, "Manage resources")
                self.client.logout()

    def test_dashboard_manage_button_hidden_for_qa_non_head(self):
        self.login(self.qa_member_user)
        response = self.client.get(reverse("dashboard_home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Department Resources")
        self.assertNotContains(response, "Manage resources")

    # Viewer tests
    def test_authenticated_staff_can_open_viewer(self):
        self.login(self.normal_user)
        response = self.client.get(reverse("department_resources:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Department Resources")

    def test_anonymous_cannot_open_viewer(self):
        response = self.client.get(reverse("department_resources:list"))
        self.assertEqual(response.status_code, 302)

    def test_active_resources_appear_in_viewer(self):
        self.login(self.normal_user)
        response = self.client.get(reverse("department_resources:list"))
        self.assertContains(response, "Forms")
        self.assertContains(response, "Staff Leave Form")

    def test_inactive_document_not_visible_to_normal_viewer(self):
        self.login(self.normal_user)
        response = self.client.get(reverse("department_resources:list"))
        self.assertNotContains(response, "Archived Guideline")

    def test_empty_state_when_no_active_resources(self):
        DepartmentResourceDocument.objects.all().update(is_active=False)
        DepartmentResourceSection.objects.all().update(is_active=False)
        self.login(self.normal_user)
        response = self.client.get(reverse("department_resources:list"))
        self.assertContains(response, "No department resources have been uploaded yet.")

    # Management tests
    def test_normal_staff_cannot_open_management_page(self):
        self.login(self.normal_user)
        response = self.client.get(reverse("department_resources:manage"))
        self.assertEqual(response.status_code, 403)

    def test_hod_hou_qa_head_superuser_can_open_management_page(self):
        for user in (self.hod_user, self.hou_user, self.qa_head_user, self.superuser):
            with self.subTest(user=user.username):
                self.login(user)
                response = self.client.get(reverse("department_resources:manage"))
                self.assertEqual(response.status_code, 200)
                self.client.logout()

    def test_qa_head_can_create_section(self):
        self.login(self.qa_head_user)
        response = self.client.post(
            reverse("department_resources:section_create"),
            {
                "title": "QA Guidelines",
                "description": "For QA workflows",
                "sort_order": 3,
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            DepartmentResourceSection.objects.filter(title="QA Guidelines").exists()
        )

    def test_hod_can_upload_document(self):
        self.login(self.hod_user)
        response = self.client.post(
            reverse("department_resources:document_upload"),
            {
                "section": self.section.id,
                "title": "Process Guide",
                "description": "Process guide",
                "file": SimpleUploadedFile("process-guide.pdf", b"guide-content"),
                "sort_order": 4,
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            DepartmentResourceDocument.objects.filter(title="Process Guide").exists()
        )

    def test_normal_staff_cannot_upload_document(self):
        self.login(self.normal_user)
        response = self.client.post(
            reverse("department_resources:document_upload"),
            {
                "section": self.section.id,
                "title": "Unauthorized Upload",
                "file": SimpleUploadedFile("unauth.txt", b"blocked"),
            },
        )
        self.assertEqual(response.status_code, 403)

    # Download tests
    def test_normal_authenticated_staff_can_download_active_document(self):
        self.login(self.normal_user)
        response = self.client.get(
            reverse("department_resources:document_download", args=[self.active_document.id])
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment;", response["Content-Disposition"])

    def test_anonymous_cannot_download_document(self):
        response = self.client.get(
            reverse("department_resources:document_download", args=[self.active_document.id])
        )
        self.assertEqual(response.status_code, 302)

    def test_normal_staff_cannot_download_inactive_document(self):
        self.login(self.normal_user)
        response = self.client.get(
            reverse("department_resources:document_download", args=[self.inactive_document.id])
        )
        self.assertEqual(response.status_code, 403)

    def test_manager_can_download_inactive_document(self):
        self.login(self.hod_user)
        response = self.client.get(
            reverse("department_resources:document_download", args=[self.inactive_document.id])
        )
        self.assertEqual(response.status_code, 200)

    def test_central_audit_section_created(self):
        self.login(self.qa_head_user)
        self.client.post(
            reverse("department_resources:section_create"),
            {
                "title": "Audit Section New",
                "description": "D",
                "sort_order": 9,
                "is_active": "on",
            },
        )
        sec = DepartmentResourceSection.objects.get(title="Audit Section New")
        self.assertTrue(
            AuditLog.objects.filter(
                action="DEPT_RESOURCE_SECTION_CREATED",
                entity_type="DepartmentResourceSection",
                entity_id=str(sec.pk),
            ).exists()
        )

    def test_central_audit_section_updated(self):
        self.login(self.hod_user)
        self.client.post(
            reverse("department_resources:section_edit", args=[self.section.id]),
            {
                "title": "Forms Updated",
                "description": self.section.description,
                "sort_order": self.section.sort_order,
                "is_active": "on",
            },
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="DEPT_RESOURCE_SECTION_UPDATED",
                entity_type="DepartmentResourceSection",
                entity_id=str(self.section.id),
            ).exists()
        )

    def test_central_audit_section_archived(self):
        sec = DepartmentResourceSection.objects.create(
            title="To Archive",
            description="x",
            branch=UtasBranch.MUSCAT,
            sort_order=99,
            is_active=True,
            created_by=self.hod_user,
        )
        self.login(self.hod_user)
        self.client.post(reverse("department_resources:section_archive", args=[sec.id]))
        self.assertTrue(
            AuditLog.objects.filter(
                action="DEPT_RESOURCE_SECTION_ARCHIVED",
                entity_type="DepartmentResourceSection",
                entity_id=str(sec.pk),
            ).exists()
        )

    def test_central_audit_document_uploaded(self):
        self.login(self.hod_user)
        self.client.post(
            reverse("department_resources:document_upload"),
            {
                "section": self.section.id,
                "title": "Central Upload Doc",
                "description": "d",
                "file": SimpleUploadedFile("cu.pdf", b"x"),
                "sort_order": 50,
                "is_active": "on",
            },
        )
        doc = DepartmentResourceDocument.objects.get(title="Central Upload Doc")
        self.assertTrue(
            AuditLog.objects.filter(
                action="DEPT_RESOURCE_DOCUMENT_UPLOADED",
                entity_type="DepartmentResourceDocument",
                entity_id=str(doc.pk),
            ).exists()
        )

    def test_central_audit_document_updated(self):
        self.login(self.hod_user)
        self.client.post(
            reverse("department_resources:document_edit", args=[self.active_document.id]),
            {
                "section": self.section.id,
                "title": "Staff Leave Form Renamed",
                "description": self.active_document.description,
                "sort_order": self.active_document.sort_order,
                "is_active": "on",
            },
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="DEPT_RESOURCE_DOCUMENT_UPDATED",
                entity_type="DepartmentResourceDocument",
                entity_id=str(self.active_document.id),
            ).exists()
        )

    def test_central_audit_document_archived(self):
        doc = DepartmentResourceDocument.objects.create(
            section=self.section,
            title="Doc To Archive",
            description="",
            file=SimpleUploadedFile("arch2.pdf", b"z"),
            original_filename="arch2.pdf",
            uploaded_by=self.hod_user,
            sort_order=60,
            is_active=True,
        )
        self.login(self.hod_user)
        self.client.post(reverse("department_resources:document_archive", args=[doc.id]))
        self.assertTrue(
            AuditLog.objects.filter(
                action="DEPT_RESOURCE_DOCUMENT_ARCHIVED",
                entity_type="DepartmentResourceDocument",
                entity_id=str(doc.pk),
            ).exists()
        )

    def test_document_download_does_not_create_central_dept_resource_audit(self):
        n0 = AuditLog.objects.filter(
            entity_type__in=("DepartmentResourceSection", "DepartmentResourceDocument")
        ).count()
        self.login(self.normal_user)
        self.client.get(
            reverse("department_resources:document_download", args=[self.active_document.id])
        )
        n1 = AuditLog.objects.filter(
            entity_type__in=("DepartmentResourceSection", "DepartmentResourceDocument")
        ).count()
        self.assertEqual(n0, n1)

    def test_manager_sees_dept_resource_audit_in_dashboard_scope(self):
        self.login(self.hod_user)
        self.client.post(
            reverse("department_resources:section_create"),
            {
                "title": "Scope Visibility Section",
                "description": "S",
                "sort_order": 88,
                "is_active": "on",
            },
        )
        sec = DepartmentResourceSection.objects.get(title="Scope Visibility Section")
        logs = get_audit_logs_for_user(self.hod_user, limit=200)
        self.assertTrue(
            any(
                log.action == "DEPT_RESOURCE_SECTION_CREATED"
                and log.entity_type == "DepartmentResourceSection"
                and log.entity_id == str(sec.pk)
                for log in logs
            )
        )

    def test_normal_user_cannot_see_dept_resource_audit_in_scope(self):
        self.login(self.hod_user)
        self.client.post(
            reverse("department_resources:section_create"),
            {
                "title": "Hidden From Normal Section",
                "description": "H",
                "sort_order": 87,
                "is_active": "on",
            },
        )
        sec = DepartmentResourceSection.objects.get(title="Hidden From Normal Section")
        logs = get_audit_logs_for_user(self.normal_user, limit=200)
        self.assertFalse(
            any(
                log.entity_type == "DepartmentResourceSection" and log.entity_id == str(sec.pk)
                for log in logs
            )
        )

