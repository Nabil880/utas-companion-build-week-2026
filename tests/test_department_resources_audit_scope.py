"""BS-4C: Department Resources central AuditLog scope integration."""

import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.dashboard.audit_scope import get_audit_logs_for_user, user_may_view_scoped_audit_log
from apps.department_resources.models import (
    DepartmentResourceDocument,
    DepartmentResourceSection,
)
from apps.workflows.audit_log import create_audit_log, resolve_audit_scope
from apps.workflows.models import AuditLog

User = get_user_model()
TEST_MEDIA_ROOT = tempfile.mkdtemp(prefix="dept-resources-audit-test-")


@override_settings(MEDIA_ROOT=TEST_MEDIA_ROOT)
class DepartmentResourcesCentralAuditScopeBS4CTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        try:
            shutil.rmtree(TEST_MEDIA_ROOT, ignore_errors=True)
        except Exception:
            pass

    @classmethod
    def setUpTestData(cls):
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "HOD"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )

        cls.superuser = User.objects.create_superuser(
            username="drac_super",
            email="drac_super@example.com",
            password="drac-pass",
        )
        cls.muscat_hod = User.objects.create_user(
            username="drac_hod_m",
            email="drac_hod_m@example.com",
            password="drac-pass",
        )
        cls.nizwa_hod = User.objects.create_user(
            username="drac_hod_n",
            email="drac_hod_n@example.com",
            password="drac-pass",
        )
        cls.muscat_staff = User.objects.create_user(
            username="drac_staff_m",
            email="drac_staff_m@example.com",
            password="drac-pass",
        )

        StaffProfile.objects.create(
            user=cls.muscat_hod,
            name="Muscat HOD",
            email=cls.muscat_hod.email,
            role=cls.role_hod,
            branch=UtasBranch.MUSCAT,
            department="Engineering & Technology",
        )
        StaffProfile.objects.create(
            user=cls.nizwa_hod,
            name="Nizwa HOD",
            email=cls.nizwa_hod.email,
            role=cls.role_hod,
            branch=UtasBranch.NIZWA,
            department="Engineering & Technology",
        )
        StaffProfile.objects.create(
            user=cls.muscat_staff,
            name="Muscat Staff",
            email=cls.muscat_staff.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            department="Engineering & Technology",
        )

        cls.muscat_section = DepartmentResourceSection.objects.create(
            title="Muscat Policies",
            branch=UtasBranch.MUSCAT,
            created_by=cls.muscat_hod,
        )
        cls.nizwa_section = DepartmentResourceSection.objects.create(
            title="Nizwa Policies",
            branch=UtasBranch.NIZWA,
            created_by=cls.nizwa_hod,
        )
        cls.legacy_section = DepartmentResourceSection.objects.create(
            title="Legacy Policies",
            branch="",
            created_by=cls.muscat_hod,
        )
        cls.muscat_doc = DepartmentResourceDocument.objects.create(
            section=cls.muscat_section,
            title="Muscat Doc",
            file=SimpleUploadedFile("muscat.pdf", b"m"),
            original_filename="muscat.pdf",
            uploaded_by=cls.muscat_hod,
        )
        cls.nizwa_doc = DepartmentResourceDocument.objects.create(
            section=cls.nizwa_section,
            title="Nizwa Doc",
            file=SimpleUploadedFile("nizwa.pdf", b"n"),
            original_filename="nizwa.pdf",
            uploaded_by=cls.nizwa_hod,
        )
        cls.legacy_doc = DepartmentResourceDocument.objects.create(
            section=cls.legacy_section,
            title="Legacy Doc",
            file=SimpleUploadedFile("legacy.pdf", b"l"),
            original_filename="legacy.pdf",
            uploaded_by=cls.muscat_hod,
        )

    def login(self, user):
        self.client.login(username=user.username, password="drac-pass")

    def _latest_log(self, action: str, entity_type: str, entity_id: int) -> AuditLog:
        return AuditLog.objects.filter(
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
        ).latest("id")

    def test_section_create_audit_gets_scope_branch(self):
        self.login(self.muscat_hod)
        self.client.post(
            reverse("department_resources:section_create"),
            {
                "title": "Audit Scope Section",
                "description": "d",
                "sort_order": 1,
                "is_active": "on",
            },
        )
        section = DepartmentResourceSection.objects.get(title="Audit Scope Section")
        log = self._latest_log(
            "DEPT_RESOURCE_SECTION_CREATED", "DepartmentResourceSection", section.pk
        )
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)
        self.assertEqual(log.scope_unit, "")
        self.assertEqual(log.scope_department, "")
        self.assertIn("title", log.after)

    def test_section_update_audit_gets_scope_branch(self):
        self.login(self.muscat_hod)
        self.client.post(
            reverse("department_resources:section_edit", args=[self.muscat_section.id]),
            {
                "title": "Muscat Policies Updated",
                "description": "",
                "sort_order": 1,
                "is_active": "on",
            },
        )
        log = self._latest_log(
            "DEPT_RESOURCE_SECTION_UPDATED",
            "DepartmentResourceSection",
            self.muscat_section.id,
        )
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)
        self.assertIn("title", log.before)
        self.assertIn("title", log.after)

    def test_section_archive_audit_gets_scope_branch(self):
        sec = DepartmentResourceSection.objects.create(
            title="To Archive Audit",
            branch=UtasBranch.MUSCAT,
            created_by=self.muscat_hod,
        )
        self.login(self.muscat_hod)
        self.client.post(reverse("department_resources:section_archive", args=[sec.id]))
        log = self._latest_log(
            "DEPT_RESOURCE_SECTION_ARCHIVED", "DepartmentResourceSection", sec.pk
        )
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)

    def test_document_upload_audit_gets_scope_branch_from_section(self):
        self.login(self.muscat_hod)
        self.client.post(
            reverse("department_resources:document_upload"),
            {
                "section": self.muscat_section.id,
                "title": "Uploaded For Audit",
                "description": "",
                "file": SimpleUploadedFile("upload.pdf", b"u"),
                "sort_order": 1,
                "is_active": "on",
            },
        )
        doc = DepartmentResourceDocument.objects.get(title="Uploaded For Audit")
        log = self._latest_log(
            "DEPT_RESOURCE_DOCUMENT_UPLOADED", "DepartmentResourceDocument", doc.pk
        )
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)
        self.assertEqual(log.after["section_id"], self.muscat_section.id)

    def test_document_update_audit_gets_scope_branch(self):
        self.login(self.muscat_hod)
        self.client.post(
            reverse("department_resources:document_edit", args=[self.muscat_doc.id]),
            {
                "section": self.muscat_section.id,
                "title": "Muscat Doc Renamed",
                "description": "",
                "sort_order": 1,
                "is_active": "on",
            },
        )
        log = self._latest_log(
            "DEPT_RESOURCE_DOCUMENT_UPDATED",
            "DepartmentResourceDocument",
            self.muscat_doc.id,
        )
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)

    def test_document_archive_audit_gets_scope_branch(self):
        doc = DepartmentResourceDocument.objects.create(
            section=self.muscat_section,
            title="Archive Audit Doc",
            file=SimpleUploadedFile("arch.pdf", b"a"),
            original_filename="arch.pdf",
            uploaded_by=self.muscat_hod,
        )
        self.login(self.muscat_hod)
        self.client.post(reverse("department_resources:document_archive", args=[doc.id]))
        log = self._latest_log(
            "DEPT_RESOURCE_DOCUMENT_ARCHIVED", "DepartmentResourceDocument", doc.pk
        )
        self.assertEqual(log.scope_branch, UtasBranch.MUSCAT)

    def test_resolve_audit_scope_blank_when_section_branch_blank(self):
        scope = resolve_audit_scope(
            "DepartmentResourceSection", self.legacy_section.pk
        )
        self.assertEqual(scope.branch, "")
        doc_scope = resolve_audit_scope(
            "DepartmentResourceDocument", self.legacy_doc.pk
        )
        self.assertEqual(doc_scope.branch, "")

    def test_muscat_manager_sees_muscat_audit_not_nizwa(self):
        muscat_log = create_audit_log(
            self.muscat_hod,
            "DEPT_RESOURCE_SECTION_CREATED",
            "DepartmentResourceSection",
            self.muscat_section.pk,
            after={"title": self.muscat_section.title},
        )
        nizwa_log = create_audit_log(
            self.nizwa_hod,
            "DEPT_RESOURCE_SECTION_CREATED",
            "DepartmentResourceSection",
            self.nizwa_section.pk,
            after={"title": self.nizwa_section.title},
        )
        self.assertTrue(user_may_view_scoped_audit_log(self.muscat_hod, muscat_log))
        self.assertFalse(user_may_view_scoped_audit_log(self.muscat_hod, nizwa_log))

        logs = get_audit_logs_for_user(self.muscat_hod, limit=50)
        log_ids = {log.id for log in logs}
        self.assertIn(muscat_log.id, log_ids)
        self.assertNotIn(nizwa_log.id, log_ids)

    def test_superuser_sees_both_branch_audit_rows(self):
        muscat_log = create_audit_log(
            self.muscat_hod,
            "DEPT_RESOURCE_DOCUMENT_UPLOADED",
            "DepartmentResourceDocument",
            self.muscat_doc.pk,
        )
        nizwa_log = create_audit_log(
            self.nizwa_hod,
            "DEPT_RESOURCE_DOCUMENT_UPLOADED",
            "DepartmentResourceDocument",
            self.nizwa_doc.pk,
        )
        self.assertTrue(user_may_view_scoped_audit_log(self.superuser, muscat_log))
        self.assertTrue(user_may_view_scoped_audit_log(self.superuser, nizwa_log))

    def test_normal_staff_cannot_see_department_resources_audit(self):
        log = create_audit_log(
            self.muscat_hod,
            "DEPT_RESOURCE_SECTION_CREATED",
            "DepartmentResourceSection",
            self.muscat_section.pk,
        )
        self.assertFalse(user_may_view_scoped_audit_log(self.muscat_staff, log))
        logs = get_audit_logs_for_user(self.muscat_staff, limit=50)
        self.assertNotIn(log.id, {entry.id for entry in logs})

    def test_legacy_blank_branch_audit_conservative_for_muscat_manager(self):
        log = create_audit_log(
            self.muscat_hod,
            "DEPT_RESOURCE_DOCUMENT_UPLOADED",
            "DepartmentResourceDocument",
            self.legacy_doc.pk,
        )
        self.assertEqual(log.scope_branch, "")
        self.assertFalse(user_may_view_scoped_audit_log(self.muscat_hod, log))
        self.assertTrue(user_may_view_scoped_audit_log(self.superuser, log))
