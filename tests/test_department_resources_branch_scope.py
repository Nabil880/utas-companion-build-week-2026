"""BS-4A: Department Resources section branch field, stamping, and display."""

import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Committee, CommitteeMembership, Role, StaffProfile, UserRole
from apps.accounts.utas_branches import UtasBranch
from apps.department_resources.models import (
    DepartmentResourceDocument,
    DepartmentResourceSection,
)

User = get_user_model()
TEST_MEDIA_ROOT = tempfile.mkdtemp(prefix="dept-resources-branch-test-")


@override_settings(MEDIA_ROOT=TEST_MEDIA_ROOT)
class DepartmentResourcesBranchScopeBS4ATests(TestCase):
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
            username="drbs_super",
            email="drbs_super@example.com",
            password="drbs-pass",
        )
        cls.hod_user = User.objects.create_user(
            username="drbs_hod",
            email="drbs_hod@example.com",
            password="drbs-pass",
        )
        cls.qa_head_user = User.objects.create_user(
            username="drbs_qa_head",
            email="drbs_qa_head@example.com",
            password="drbs-pass",
        )
        cls.blank_branch_user = User.objects.create_user(
            username="drbs_blank_branch",
            email="drbs_blank_branch@example.com",
            password="drbs-pass",
        )
        cls.no_profile_user = User.objects.create_user(
            username="drbs_no_profile",
            email="drbs_no_profile@example.com",
            password="drbs-pass",
        )

        StaffProfile.objects.create(
            user=cls.hod_user,
            name="HOD Muscat",
            email=cls.hod_user.email,
            role=cls.role_hod,
            branch=UtasBranch.MUSCAT,
            department="Engineering & Technology",
        )
        StaffProfile.objects.create(
            user=cls.qa_head_user,
            name="QA Head Muscat",
            email=cls.qa_head_user.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            department="Engineering & Technology",
        )
        StaffProfile.objects.create(
            user=cls.blank_branch_user,
            name="Blank Branch HOD",
            email=cls.blank_branch_user.email,
            role=cls.role_hod,
            branch="",
            department="Engineering & Technology",
        )

        qa_committee = Committee.objects.create(
            name="Quality Assurance",
            scope_level="DEPARTMENT",
            branch=UtasBranch.MUSCAT,
            unit="",
            department="Engineering & Technology",
            active=True,
        )
        CommitteeMembership.objects.create(
            committee=qa_committee,
            staff_profile=cls.qa_head_user.staff_profile,
            role="HEAD",
        )

        cls.branched_section = DepartmentResourceSection.objects.create(
            title="Muscat Forms",
            description="Branch-tagged section",
            branch=UtasBranch.MUSCAT,
            sort_order=1,
            is_active=True,
            created_by=cls.hod_user,
        )
        DepartmentResourceDocument.objects.create(
            section=cls.branched_section,
            title="Muscat Doc",
            file=SimpleUploadedFile("muscat.docx", b"muscat"),
            original_filename="muscat.docx",
            uploaded_by=cls.hod_user,
            is_active=True,
        )
        cls.legacy_blank_section = DepartmentResourceSection.objects.create(
            title="Legacy Blank Section",
            description="Pre-BS-4A section",
            branch="",
            sort_order=99,
            is_active=True,
            created_by=cls.hod_user,
        )

    def login(self, user):
        self.client.login(username=user.username, password="drbs-pass")

    def _section_post_data(self, **overrides):
        data = {
            "title": "New Section",
            "description": "Desc",
            "sort_order": 5,
            "is_active": "on",
        }
        data.update(overrides)
        return data

    def test_non_superuser_section_create_stamps_creator_branch(self):
        self.login(self.hod_user)
        response = self.client.post(
            reverse("department_resources:section_create"),
            self._section_post_data(title="HOD Section"),
        )
        self.assertEqual(response.status_code, 302)
        section = DepartmentResourceSection.objects.get(title="HOD Section")
        self.assertEqual(section.branch, UtasBranch.MUSCAT)

    def test_non_superuser_blank_branch_cannot_create_section(self):
        self.login(self.blank_branch_user)
        response = self.client.post(
            reverse("department_resources:section_create"),
            self._section_post_data(title="Should Fail"),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            DepartmentResourceSection.objects.filter(title="Should Fail").exists()
        )
        self.assertContains(response, "no branch set", status_code=200)

    def test_non_superuser_missing_profile_cannot_create_section(self):
        UserRole.objects.create(user=self.no_profile_user, role=self.role_hod)
        self.login(self.no_profile_user)
        response = self.client.post(
            reverse("department_resources:section_create"),
            self._section_post_data(title="No Profile Section"),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            DepartmentResourceSection.objects.filter(title="No Profile Section").exists()
        )
        self.assertContains(response, "staff profile is required", status_code=200)

    def test_superuser_section_create_requires_explicit_branch(self):
        self.login(self.superuser)
        response = self.client.post(
            reverse("department_resources:section_create"),
            self._section_post_data(title="Super Missing Branch"),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            DepartmentResourceSection.objects.filter(title="Super Missing Branch").exists()
        )
        self.assertContains(response, "Select the branch", status_code=200)

    def test_superuser_section_create_stores_selected_branch(self):
        self.login(self.superuser)
        response = self.client.post(
            reverse("department_resources:section_create"),
            self._section_post_data(
                title="Nizwa Section",
                branch=UtasBranch.NIZWA,
            ),
        )
        self.assertEqual(response.status_code, 302)
        section = DepartmentResourceSection.objects.get(title="Nizwa Section")
        self.assertEqual(section.branch, UtasBranch.NIZWA)

    def test_branch_appears_on_list_and_manage_pages(self):
        self.login(self.hod_user)
        list_response = self.client.get(reverse("department_resources:list"))
        self.assertContains(list_response, "Muscat")
        manage_response = self.client.get(reverse("department_resources:manage"))
        self.assertContains(manage_response, "Muscat")

    def test_legacy_blank_branch_section_does_not_crash_pages(self):
        self.login(self.hod_user)
        list_response = self.client.get(reverse("department_resources:list"))
        self.assertEqual(list_response.status_code, 200)
        self.assertNotContains(list_response, "Legacy Blank Section")
        manage_response = self.client.get(reverse("department_resources:manage"))
        self.assertEqual(manage_response.status_code, 200)
        self.assertNotContains(manage_response, "Legacy Blank Section")
        self.client.logout()
        self.login(self.superuser)
        super_manage = self.client.get(reverse("department_resources:manage"))
        self.assertEqual(super_manage.status_code, 200)
        self.assertContains(super_manage, "Legacy Blank Section")

    def test_non_superuser_form_shows_branch_hint(self):
        self.login(self.hod_user)
        response = self.client.get(reverse("department_resources:section_create"))
        self.assertContains(response, "Branch:")
        self.assertContains(response, "Muscat")
        self.assertContains(response, "from your staff profile")


@override_settings(MEDIA_ROOT=TEST_MEDIA_ROOT)
class DepartmentResourcesBranchScopeBS4BTests(TestCase):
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
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "HOU"})
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer"}
        )

        cls.superuser = User.objects.create_superuser(
            username="drbs4b_super",
            email="drbs4b_super@example.com",
            password="drbs4b-pass",
        )
        cls.muscat_staff = User.objects.create_user(
            username="drbs4b_staff_m",
            email="drbs4b_staff_m@example.com",
            password="drbs4b-pass",
        )
        cls.muscat_hod = User.objects.create_user(
            username="drbs4b_hod_m",
            email="drbs4b_hod_m@example.com",
            password="drbs4b-pass",
        )
        cls.nizwa_hod = User.objects.create_user(
            username="drbs4b_hod_n",
            email="drbs4b_hod_n@example.com",
            password="drbs4b-pass",
        )
        cls.blank_branch_staff = User.objects.create_user(
            username="drbs4b_blank",
            email="drbs4b_blank@example.com",
            password="drbs4b-pass",
        )

        StaffProfile.objects.create(
            user=cls.muscat_staff,
            name="Muscat Staff",
            email=cls.muscat_staff.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            department="Engineering & Technology",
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
            user=cls.blank_branch_staff,
            name="Blank Branch Staff",
            email=cls.blank_branch_staff.email,
            role=cls.role_lecturer,
            branch="",
            department="Engineering & Technology",
        )

        cls.muscat_section = DepartmentResourceSection.objects.create(
            title="Forms",
            description="Muscat forms",
            branch=UtasBranch.MUSCAT,
            sort_order=1,
            is_active=True,
            created_by=cls.muscat_hod,
        )
        cls.nizwa_section = DepartmentResourceSection.objects.create(
            title="Forms",
            description="Nizwa forms",
            branch=UtasBranch.NIZWA,
            sort_order=1,
            is_active=True,
            created_by=cls.nizwa_hod,
        )
        cls.legacy_blank_section = DepartmentResourceSection.objects.create(
            title="Legacy Forms",
            description="Blank branch",
            branch="",
            sort_order=99,
            is_active=True,
            created_by=cls.muscat_hod,
        )
        cls.muscat_doc = DepartmentResourceDocument.objects.create(
            section=cls.muscat_section,
            title="Muscat Leave Form",
            file=SimpleUploadedFile("muscat-leave.docx", b"muscat"),
            original_filename="muscat-leave.docx",
            uploaded_by=cls.muscat_hod,
            is_active=True,
        )
        cls.nizwa_doc = DepartmentResourceDocument.objects.create(
            section=cls.nizwa_section,
            title="Nizwa Leave Form",
            file=SimpleUploadedFile("nizwa-leave.docx", b"nizwa"),
            original_filename="nizwa-leave.docx",
            uploaded_by=cls.nizwa_hod,
            is_active=True,
        )
        cls.muscat_inactive_doc = DepartmentResourceDocument.objects.create(
            section=cls.muscat_section,
            title="Muscat Archived",
            file=SimpleUploadedFile("muscat-archived.pdf", b"archived"),
            original_filename="muscat-archived.pdf",
            uploaded_by=cls.muscat_hod,
            is_active=False,
        )
        DepartmentResourceDocument.objects.create(
            section=cls.legacy_blank_section,
            title="Legacy Doc",
            file=SimpleUploadedFile("legacy.docx", b"legacy"),
            original_filename="legacy.docx",
            uploaded_by=cls.muscat_hod,
            is_active=True,
        )

    def login(self, user):
        self.client.login(username=user.username, password="drbs4b-pass")

    def test_muscat_staff_sees_muscat_section_not_nizwa(self):
        self.login(self.muscat_staff)
        response = self.client.get(reverse("department_resources:list"))
        self.assertContains(response, "Muscat Leave Form")
        self.assertNotContains(response, "Nizwa Leave Form")

    def test_muscat_staff_cannot_download_nizwa_document(self):
        self.login(self.muscat_staff)
        response = self.client.get(
            reverse("department_resources:document_download", args=[self.nizwa_doc.id])
        )
        self.assertEqual(response.status_code, 403)

    def test_blank_branch_staff_sees_no_resources(self):
        self.login(self.blank_branch_staff)
        response = self.client.get(reverse("department_resources:list"))
        self.assertNotContains(response, "Muscat Leave Form")
        self.assertNotContains(response, "Nizwa Leave Form")

    def test_legacy_blank_section_hidden_from_normal_staff(self):
        self.login(self.muscat_staff)
        response = self.client.get(reverse("department_resources:list"))
        self.assertNotContains(response, "Legacy Doc")

    def test_muscat_manager_cannot_manage_nizwa_section(self):
        self.login(self.muscat_hod)
        response = self.client.get(
            reverse("department_resources:section_edit", args=[self.nizwa_section.id])
        )
        self.assertEqual(response.status_code, 403)

    def test_muscat_manager_cannot_archive_nizwa_section(self):
        self.login(self.muscat_hod)
        response = self.client.post(
            reverse("department_resources:section_archive", args=[self.nizwa_section.id])
        )
        self.assertEqual(response.status_code, 403)
        self.nizwa_section.refresh_from_db()
        self.assertTrue(self.nizwa_section.is_active)

    def test_muscat_manager_cannot_upload_into_nizwa_section(self):
        self.login(self.muscat_hod)
        response = self.client.post(
            reverse("department_resources:document_upload"),
            {
                "section": self.nizwa_section.id,
                "title": "Cross Branch Upload",
                "description": "",
                "file": SimpleUploadedFile("cross.docx", b"cross"),
                "sort_order": 1,
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            DepartmentResourceDocument.objects.filter(title="Cross Branch Upload").exists()
        )

    def test_muscat_manager_cannot_edit_nizwa_document(self):
        self.login(self.muscat_hod)
        response = self.client.get(
            reverse("department_resources:document_edit", args=[self.nizwa_doc.id])
        )
        self.assertEqual(response.status_code, 403)

    def test_muscat_manager_cannot_archive_nizwa_document(self):
        self.login(self.muscat_hod)
        response = self.client.post(
            reverse("department_resources:document_archive", args=[self.nizwa_doc.id])
        )
        self.assertEqual(response.status_code, 403)
        self.nizwa_doc.refresh_from_db()
        self.assertTrue(self.nizwa_doc.is_active)

    def test_superuser_can_manage_all_branches(self):
        self.login(self.superuser)
        manage = self.client.get(reverse("department_resources:manage"))
        self.assertContains(manage, "Muscat Leave Form")
        self.assertContains(manage, "Nizwa Leave Form")
        self.assertContains(manage, "Legacy Forms")

    def test_legacy_blank_section_manageable_only_by_superuser(self):
        self.login(self.muscat_hod)
        manage = self.client.get(reverse("department_resources:manage"))
        self.assertNotContains(manage, "Legacy Forms")
        self.client.logout()
        self.login(self.superuser)
        manage = self.client.get(reverse("department_resources:manage"))
        self.assertContains(manage, "Legacy Forms")

    def test_upload_section_dropdown_same_branch_only(self):
        self.login(self.muscat_hod)
        response = self.client.get(reverse("department_resources:document_upload"))
        section_field = response.context["form"].fields["section"]
        section_ids = set(section_field.queryset.values_list("pk", flat=True))
        self.assertIn(self.muscat_section.id, section_ids)
        self.assertNotIn(self.nizwa_section.id, section_ids)

    def test_document_edit_cannot_move_to_other_branch_section(self):
        self.login(self.muscat_hod)
        response = self.client.post(
            reverse("department_resources:document_edit", args=[self.muscat_doc.id]),
            {
                "section": self.nizwa_section.id,
                "title": self.muscat_doc.title,
                "description": "",
                "sort_order": self.muscat_doc.sort_order,
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.muscat_doc.refresh_from_db()
        self.assertEqual(self.muscat_doc.section_id, self.muscat_section.id)

    def test_same_branch_active_download_succeeds(self):
        self.login(self.muscat_staff)
        response = self.client.get(
            reverse("department_resources:document_download", args=[self.muscat_doc.id])
        )
        self.assertEqual(response.status_code, 200)

    def test_normal_staff_cannot_download_inactive_same_branch_document(self):
        self.login(self.muscat_staff)
        response = self.client.get(
            reverse(
                "department_resources:document_download",
                args=[self.muscat_inactive_doc.id],
            )
        )
        self.assertEqual(response.status_code, 403)

    def test_manager_can_download_inactive_same_branch_document(self):
        self.login(self.muscat_hod)
        response = self.client.get(
            reverse(
                "department_resources:document_download",
                args=[self.muscat_inactive_doc.id],
            )
        )
        self.assertEqual(response.status_code, 200)

