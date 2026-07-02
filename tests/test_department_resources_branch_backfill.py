"""BS-4D: Department Resources section branch backfill command."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.department_resources.branch_backfill import (
    DepartmentResourceBranchBackfillCandidate,
    DepartmentResourceBranchBackfillReport,
    apply_department_resources_branch_backfill,
    build_department_resources_branch_backfill_report,
    classify_section_branch_backfill,
)
from apps.department_resources.models import (
    DepartmentResourceDocument,
    DepartmentResourceSection,
)

User = get_user_model()


class DepartmentResourcesBranchBackfillTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "HOD"})
        cls.creator_m = User.objects.create_user(
            username="drbf_creator_m",
            email="drbf_creator_m@example.com",
            password="pw",
        )
        cls.uploader_n = User.objects.create_user(
            username="drbf_uploader_n",
            email="drbf_uploader_n@example.com",
            password="pw",
        )
        cls.no_profile = User.objects.create_user(
            username="drbf_no_profile",
            email="drbf_no_profile@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=cls.creator_m,
            name="Muscat Creator",
            email=cls.creator_m.email,
            role=cls.role_hod,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.uploader_n,
            name="Nizwa Uploader",
            email=cls.uploader_n.email,
            role=cls.role_hod,
            branch=UtasBranch.NIZWA,
        )

    def _section(self, **kwargs):
        defaults = dict(
            title="Backfill Section",
            branch="",
            created_by=self.creator_m,
        )
        defaults.update(kwargs)
        return DepartmentResourceSection.objects.create(**defaults)

    def test_dry_run_does_not_modify_data(self):
        section = self._section()
        report = build_department_resources_branch_backfill_report()
        self.assertGreaterEqual(len(report.manual_review), 1)
        section.refresh_from_db()
        self.assertEqual(section.branch, "")

    def test_apply_updates_zero_without_automatic_candidates(self):
        section = self._section(title="Manual Only")
        report = build_department_resources_branch_backfill_report()
        self.assertEqual(len(report.candidates), 0)
        applied = apply_department_resources_branch_backfill(report)
        self.assertEqual(applied, 0)
        section.refresh_from_db()
        self.assertEqual(section.branch, "")

    def test_creator_profile_is_manual_review_not_automatic_candidate(self):
        section = self._section()
        reason, candidate, manual, detail = classify_section_branch_backfill(section)
        self.assertEqual(reason, "manual_review_candidate")
        self.assertIsNone(candidate)
        self.assertIsNotNone(manual)
        self.assertEqual(manual.suggested_branch, UtasBranch.MUSCAT)
        self.assertEqual(detail, "")

    def test_uploader_branch_not_used_as_automatic_source(self):
        section = self._section(created_by=self.no_profile)
        DepartmentResourceDocument.objects.create(
            section=section,
            title="Doc",
            file=SimpleUploadedFile("x.pdf", b"x"),
            uploaded_by=self.uploader_n,
        )
        reason, candidate, manual, detail = classify_section_branch_backfill(section)
        self.assertEqual(reason, "unresolved")
        self.assertIsNone(candidate)
        self.assertIsNone(manual)
        self.assertIn("missing", detail)

    def test_unresolved_blank_creator_branch(self):
        user = User.objects.create_user(
            username="drbf_blank_creator",
            email="drbf_blank_creator@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=user,
            name="Blank",
            email=user.email,
            role=self.role_hod,
            branch="",
        )
        section = self._section(created_by=user, title="Blank Creator")
        reason, candidate, manual, detail = classify_section_branch_backfill(section)
        self.assertEqual(reason, "unresolved")
        self.assertIsNone(candidate)
        self.assertIsNone(manual)
        self.assertIn("blank", detail)

    def test_already_populated_not_changed(self):
        section = self._section(branch=UtasBranch.SOHAR, title="Populated")
        report = build_department_resources_branch_backfill_report()
        apply_department_resources_branch_backfill(report)
        section.refresh_from_db()
        self.assertEqual(section.branch, UtasBranch.SOHAR)

    def test_invalid_existing_branch_reported_not_overwritten(self):
        section = self._section(branch="NotARealBranch", title="Invalid")
        report = build_department_resources_branch_backfill_report()
        self.assertGreaterEqual(report.invalid_existing_branch, 1)
        apply_department_resources_branch_backfill(report)
        section.refresh_from_db()
        self.assertEqual(section.branch, "NotARealBranch")

    def test_apply_only_updates_fabricated_automatic_candidate(self):
        section = self._section(title="Auto Candidate")
        report = DepartmentResourceBranchBackfillReport()
        report.candidates.append(
            DepartmentResourceBranchBackfillCandidate(
                pk=section.pk,
                title=section.title,
                branch=UtasBranch.MUSCAT,
                source="explicit_test_source",
            )
        )
        applied = apply_department_resources_branch_backfill(report)
        self.assertEqual(applied, 1)
        section.refresh_from_db()
        self.assertEqual(section.branch, UtasBranch.MUSCAT)
        report.candidates.append(
            DepartmentResourceBranchBackfillCandidate(
                pk=section.pk,
                title=section.title,
                branch=UtasBranch.NIZWA,
                source="explicit_test_source",
            )
        )
        second = apply_department_resources_branch_backfill(report)
        self.assertEqual(second, 0)
        section.refresh_from_db()
        self.assertEqual(section.branch, UtasBranch.MUSCAT)

    def test_document_counts_reported_through_section(self):
        section = self._section(title="With Docs")
        DepartmentResourceDocument.objects.create(
            section=section,
            title="D1",
            file=SimpleUploadedFile("d1.pdf", b"1"),
            uploaded_by=self.creator_m,
        )
        DepartmentResourceDocument.objects.create(
            section=section,
            title="D2",
            file=SimpleUploadedFile("d2.pdf", b"2"),
            uploaded_by=self.creator_m,
        )
        report = build_department_resources_branch_backfill_report()
        manual = [m for m in report.manual_review if m.pk == section.pk]
        self.assertEqual(len(manual), 1)
        self.assertEqual(manual[0].document_count, 2)
        self.assertGreaterEqual(report.documents_affected_if_applied, 2)

    def test_management_command_dry_run_output(self):
        self._section()
        out = StringIO()
        call_command("report_department_resources_branch_backfill", stdout=out)
        output = out.getvalue()
        self.assertIn("DRY RUN", output)
        self.assertIn("Manual review candidates", output)
        self.assertIn("No safe automatic candidates", output)

    def test_management_command_apply_zero_updates(self):
        self._section()
        out = StringIO()
        call_command(
            "report_department_resources_branch_backfill",
            "--apply",
            stdout=out,
        )
        output = out.getvalue()
        self.assertIn("Sections updated: 0", output)
        self.assertIn("Manual correction is required", output)
