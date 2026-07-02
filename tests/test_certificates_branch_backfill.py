"""BS-5D: Certificates branch_snapshot backfill command."""

from __future__ import annotations

from datetime import date
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.certificates.branch_backfill import (
    CertificateBranchBackfillCandidate,
    CertificateBranchBackfillReport,
    apply_certificates_branch_backfill,
    build_certificates_branch_backfill_report,
    classify_certificate_branch_backfill,
)
from apps.certificates.models import CertificateRecipient, CertificateRequest

User = get_user_model()

U = "Computer Engineering"
DEPT = "Engineering & Technology"


class CertificatesBranchBackfillTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hr, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        cls.creator_m = User.objects.create_user(
            username="crbf_creator_m",
            email="crbf_creator_m@example.com",
            password="pw",
        )
        cls.reviewer_n = User.objects.create_user(
            username="crbf_reviewer_n",
            email="crbf_reviewer_n@example.com",
            password="pw",
        )
        cls.no_profile = User.objects.create_user(
            username="crbf_no_profile",
            email="crbf_no_profile@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=cls.creator_m,
            name="Muscat Creator",
            email=cls.creator_m.email,
            role=cls.role_hr,
            unit=U,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.reviewer_n,
            name="Nizwa Reviewer",
            email=cls.reviewer_n.email,
            role=cls.role_hr,
            unit=U,
            department=DEPT,
            branch=UtasBranch.NIZWA,
        )

    def _request(self, **kwargs):
        defaults = dict(
            created_by=self.creator_m,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot="",
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Backfill Event",
            event_date=date(2026, 6, 1),
            certificate_date=date(2026, 6, 10),
            lecture_or_topic_title="Topic",
        )
        defaults.update(kwargs)
        req = CertificateRequest.objects.create(**defaults)
        CertificateRecipient.objects.create(
            request=req,
            full_name="Recipient",
            display_order=0,
        )
        return req

    def test_dry_run_does_not_modify_data(self):
        req = self._request()
        report = build_certificates_branch_backfill_report()
        self.assertGreaterEqual(len(report.manual_review), 1)
        req.refresh_from_db()
        self.assertEqual(req.branch_snapshot, "")

    def test_apply_updates_zero_without_automatic_candidates(self):
        req = self._request(event_name="Manual Only")
        report = build_certificates_branch_backfill_report()
        self.assertEqual(len(report.candidates), 0)
        applied = apply_certificates_branch_backfill(report)
        self.assertEqual(applied, 0)
        req.refresh_from_db()
        self.assertEqual(req.branch_snapshot, "")

    def test_creator_profile_is_manual_review_not_automatic_candidate(self):
        req = self._request()
        reason, candidate, manual, detail = classify_certificate_branch_backfill(req)
        self.assertEqual(reason, "manual_review_candidate")
        self.assertIsNone(candidate)
        self.assertIsNotNone(manual)
        self.assertEqual(manual.suggested_branch, UtasBranch.MUSCAT)
        self.assertEqual(detail, "")

    def test_manual_review_unchanged_after_apply(self):
        req = self._request()
        report = build_certificates_branch_backfill_report()
        apply_certificates_branch_backfill(report)
        req.refresh_from_db()
        self.assertEqual(req.branch_snapshot, "")

    def test_unresolved_missing_staff_profile(self):
        req = self._request(created_by=self.no_profile, event_name="No Profile")
        reason, candidate, manual, detail = classify_certificate_branch_backfill(req)
        self.assertEqual(reason, "unresolved")
        self.assertIsNone(candidate)
        self.assertIsNone(manual)
        self.assertIn("missing", detail)

    def test_unresolved_blank_creator_profile_branch(self):
        user = User.objects.create_user(
            username="crbf_blank_creator",
            email="crbf_blank_creator@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=user,
            name="Blank Branch",
            email=user.email,
            role=self.role_hr,
            unit=U,
            department=DEPT,
            branch="",
        )
        req = self._request(created_by=user, event_name="Blank Creator Branch")
        reason, candidate, manual, detail = classify_certificate_branch_backfill(req)
        self.assertEqual(reason, "unresolved")
        self.assertIsNone(candidate)
        self.assertIsNone(manual)
        self.assertIn("blank", detail)

    def test_already_populated_not_changed(self):
        req = self._request(branch_snapshot=UtasBranch.SOHAR, event_name="Populated")
        report = build_certificates_branch_backfill_report()
        apply_certificates_branch_backfill(report)
        req.refresh_from_db()
        self.assertEqual(req.branch_snapshot, UtasBranch.SOHAR)

    def test_invalid_existing_branch_reported_not_overwritten(self):
        req = self._request(branch_snapshot="NotARealBranch", event_name="Invalid")
        report = build_certificates_branch_backfill_report()
        self.assertGreaterEqual(report.invalid_existing_branch, 1)
        apply_certificates_branch_backfill(report)
        req.refresh_from_db()
        self.assertEqual(req.branch_snapshot, "NotARealBranch")

    def test_no_inference_from_unit_or_department_snapshot(self):
        req = self._request(
            unit_snapshot="Nizwa Computer Engineering",
            department_snapshot="Nizwa Engineering",
            event_name="Unit Dept Only",
        )
        reason, candidate, manual, _ = classify_certificate_branch_backfill(req)
        self.assertEqual(reason, "manual_review_candidate")
        self.assertIsNone(candidate)
        self.assertEqual(manual.suggested_branch, UtasBranch.MUSCAT)

    def test_no_inference_from_recipient_activity_type_or_file_path(self):
        req = self._request(
            certificate_type=CertificateRequest.CertificateType.PARTICIPATION,
            activity_type="Nizwa workshop",
            event_name="Nizwa activity title",
            hou_reviewer=self.reviewer_n,
        )
        req.supporting_evidence = SimpleUploadedFile(
            "nizwa_evidence.pdf",
            b"evidence",
        )
        req.save(update_fields=["supporting_evidence", "updated_at"])
        CertificateRecipient.objects.filter(request=req).update(
            recipient_type=CertificateRecipient.RecipientType.EXTERNAL_GUEST,
            organization="Nizwa University",
        )
        reason, candidate, manual, _ = classify_certificate_branch_backfill(req)
        self.assertEqual(reason, "manual_review_candidate")
        self.assertIsNone(candidate)
        self.assertEqual(manual.suggested_branch, UtasBranch.MUSCAT)

    def test_apply_only_updates_fabricated_automatic_candidate(self):
        req = self._request(event_name="Auto Candidate")
        report = CertificateBranchBackfillReport()
        report.candidates.append(
            CertificateBranchBackfillCandidate(
                pk=req.pk,
                reference=req.reference_number or f"#{req.pk}",
                branch=UtasBranch.MUSCAT,
                source="explicit_test_source",
            )
        )
        applied = apply_certificates_branch_backfill(report)
        self.assertEqual(applied, 1)
        req.refresh_from_db()
        self.assertEqual(req.branch_snapshot, UtasBranch.MUSCAT)
        report.candidates.append(
            CertificateBranchBackfillCandidate(
                pk=req.pk,
                reference=req.reference_number or f"#{req.pk}",
                branch=UtasBranch.NIZWA,
                source="explicit_test_source",
            )
        )
        second = apply_certificates_branch_backfill(report)
        self.assertEqual(second, 0)
        req.refresh_from_db()
        self.assertEqual(req.branch_snapshot, UtasBranch.MUSCAT)

    def test_recipient_and_generated_file_counts_reported(self):
        req = self._request(event_name="With Files")
        req.supporting_evidence = SimpleUploadedFile("ev.pdf", b"x")
        req.preview_docx = SimpleUploadedFile("p.docx", b"x")
        req.save(update_fields=["supporting_evidence", "preview_docx", "updated_at"])
        CertificateRecipient.objects.create(
            request=req,
            full_name="Second Recipient",
            display_order=1,
        )
        report = build_certificates_branch_backfill_report()
        manual = [m for m in report.manual_review if m.pk == req.pk]
        self.assertEqual(len(manual), 1)
        self.assertEqual(manual[0].recipient_count, 2)
        self.assertEqual(manual[0].generated_file_count, 2)

    def test_limit_restricts_scan(self):
        self._request(event_name="Limit A")
        self._request(event_name="Limit B")
        report = build_certificates_branch_backfill_report(limit=1)
        self.assertEqual(report.requests_scanned, 1)

    def test_management_command_dry_run_output(self):
        self._request()
        out = StringIO()
        call_command("report_certificates_branch_backfill", stdout=out)
        output = out.getvalue()
        self.assertIn("DRY RUN", output)
        self.assertIn("Manual review candidates", output)
        self.assertIn("No safe automatic candidates", output)
        self.assertIn("does not rewrite AuditLog", output)

    def test_management_command_apply_zero_updates(self):
        self._request()
        out = StringIO()
        call_command("report_certificates_branch_backfill", "--apply", stdout=out)
        output = out.getvalue()
        self.assertIn("Requests updated: 0", output)
        self.assertIn("Manual correction is required", output)
