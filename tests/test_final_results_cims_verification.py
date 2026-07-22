"""CGA-R7B/R7C2B: CIMS handler package verification UI and upload flow."""

from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Committee, CommitteeDefinition, CommitteeMembership, Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.artifacts.models import Artifact
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.final_results.cims_packages import (
    get_or_create_cims_package,
    refresh_cims_package_comparison,
    submit_cims_package_to_ac_head,
)
from apps.final_results.cims_verification import CIMS_ARTIFACT_TYPE, visible_cims_packages_for_ac_head
from apps.final_results.models import (
    FinalResultsCimsVerification,
    FinalResultsCimsVerificationPackage,
    FinalResultsOffering,
    FinalResultsRosterEntry,
    FinalResultsTheoryMark,
)
from apps.final_results.services import ensure_assessment_scheme, ensure_blank_mark_records_for_offering, sync_section_contributions
from apps.workflows.models import AuditLog, WorkflowInstance

User = get_user_model()

FIXTURE_PDF_PATH = Path(__file__).resolve().parent / "fixtures" / "final_results" / "cims_mark_list_build_week_demo.pdf"


def _invalid_pdf():
    return SimpleUploadedFile("cims_marks.pdf", b"%PDF-1.4 invalid", content_type="application/pdf")


def _fixture_pdf():
    return SimpleUploadedFile(
        "cims_mark_list.pdf",
        FIXTURE_PDF_PATH.read_bytes(),
        content_type="application/pdf",
    )


class CimsPackageVerificationTests(TestCase):
    _offering_seq = 0

    @classmethod
    def setUpTestData(cls):
        cls.coordinator = User.objects.create_user(
            username="cims_coord", email="coord@cims.test", password="pass12345"
        )
        cls.section_lecturer = User.objects.create_user(
            username="cims_sect", email="sect@cims.test", password="pass12345"
        )
        cls.section_lecturer_two = User.objects.create_user(
            username="cims_sect2", email="sect2@cims.test", password="pass12345"
        )
        cls.pc_user = User.objects.create_user(username="cims_pc", email="pc@cims.test", password="pass12345")
        cls.hou_user = User.objects.create_user(username="cims_hou", email="hou@cims.test", password="pass12345")
        cls.cross_branch_user = User.objects.create_user(
            username="cims_cross", email="cross@cims.test", password="pass12345"
        )
        cls.superuser = User.objects.create_superuser(username="cims_admin", password="pass12345", email="admin@cims.test")

        role_pc, _ = Role.objects.get_or_create(key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"})
        role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})

        for user, email in (
            (cls.coordinator, "coord@cims.test"),
            (cls.section_lecturer, "sect@cims.test"),
            (cls.section_lecturer_two, "sect2@cims.test"),
            (cls.pc_user, "pc@cims.test"),
            (cls.hou_user, "hou@cims.test"),
            (cls.cross_branch_user, "cross@cims.test"),
        ):
            StaffProfile.objects.create(
                user=user,
                name=user.username,
                email=email,
                branch=UtasBranch.SOHAR if user == cls.cross_branch_user else UtasBranch.MUSCAT,
                unit="Engineering Computing",
                specialization="Software Engineering",
                role=role_pc if user == cls.pc_user else (role_hou if user == cls.hou_user else None),
            )

        cls.course = Course.objects.create(
            code="CIMS100",
            title="CIMS Verification Course",
            active=True,
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
            pass_grade="C",
        )
        cls.cdp = CDPDocument.objects.create(
            owner=cls.coordinator,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="S1",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={
                "faculty": [
                    {
                        "name": "Section Lecturer",
                        "email": cls.section_lecturer.email,
                        "schedule": [
                            {"section": "01", "days": "Sun", "time": "09:00"},
                            {"section": "02", "days": "Mon", "time": "10:00"},
                        ],
                    },
                    {
                        "name": "Section Lecturer Two",
                        "email": cls.section_lecturer_two.email,
                        "schedule": [{"section": "03", "days": "Tue", "time": "11:00"}],
                    },
                ],
            },
        )

    @classmethod
    def _next_semester(cls) -> str:
        cls._offering_seq += 1
        return f"S{cls._offering_seq}"

    def _offering(self, *, approved: bool = True, students=None) -> FinalResultsOffering:
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=self.coordinator,
        )
        offering = FinalResultsOffering.objects.create(
            course=self.course,
            semester=self._next_semester(),
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            source_cdp=self.cdp,
            workflow=wf,
            created_by=self.coordinator,
        )
        students = students or [
            ("S1", "1"),
            ("S2", "2"),
            ("S3", "3"),
            ("S4", "4"),
        ]
        ensure_assessment_scheme(offering)
        for student_number, section in students:
            FinalResultsRosterEntry.objects.create(
                offering=offering,
                student_number=student_number,
                student_name=f"Student {student_number}",
                section_number=section,
            )
        ensure_blank_mark_records_for_offering(offering)
        for student_number, _section in students:
            tm = FinalResultsTheoryMark.objects.get(
                roster_entry__offering=offering,
                roster_entry__student_number=student_number,
            )
            tm.test1_mark = Decimal("10")
            tm.mid_mark = Decimal("10")
            tm.test2_mark = Decimal("10")
            tm.final_exam_mark = Decimal("40")
            tm.save()
        sync_section_contributions(offering)
        if approved:
            offering.approval_status = FinalResultsOffering.APPROVAL_APPROVED
            offering.approved_at = timezone.now()
            offering.save(update_fields=["approval_status", "approved_at"])
        return offering

    def _package_for(self, offering, user):
        package, _ = get_or_create_cims_package(offering, user)
        return package

    def _parsed_upload_row(self, student_number: str, *, section: str, marks=70, grade="C+"):
        return {
            "section": section,
            "sno": "1",
            "student_number": student_number,
            "student_name": f"Student {student_number}",
            "department_name": "Engineering",
            "marks": marks,
            "result": "P",
            "grade": grade,
            "remarks": "",
        }

    def test_offering_detail_shows_package_table_after_approval(self):
        offering = self._offering()
        self.client.login(username="cims_coord", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Assigned sections")
        self.assertContains(response, "Missing sections")
        self.assertEqual(FinalResultsCimsVerificationPackage.objects.filter(offering=offering).count(), 3)

    def test_coordinator_package_includes_coordinator_owned_sections(self):
        offering = self._offering()
        package = self._package_for(offering, self.coordinator)
        self.assertEqual(package.assigned_sections_json, ["4"])

    def test_lecturer_package_includes_multiple_assigned_sections(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        self.assertEqual(package.assigned_sections_json, ["1", "2"])

    def test_handler_can_view_own_package_detail(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.get(
            reverse("final_results_cims_package_detail", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "CIMS verification package")
        self.assertContains(response, "Upload CIMS PDF")

    def test_coordinator_can_view_all_packages(self):
        offering = self._offering()
        lecturer_package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_coord", password="pass12345")
        response = self.client.get(
            reverse("final_results_cims_package_detail", kwargs={"pk": offering.pk, "package_id": lecturer_package.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'type="submit">Upload CIMS PDF')

    def test_pc_and_hou_can_view_package_read_only(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        for username in ("cims_pc", "cims_hou"):
            with self.subTest(username=username):
                self.client.login(username=username, password="pass12345")
                response = self.client.get(
                    reverse("final_results_cims_package_detail", kwargs={"pk": offering.pk, "package_id": package.pk})
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "read-only access")
                self.assertNotContains(response, 'type="submit">Upload CIMS PDF')

    def test_cross_branch_user_cannot_view_package(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_cross", password="pass12345")
        response = self.client.get(
            reverse("final_results_cims_package_detail", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(response.status_code, 403)

    def test_handler_can_upload_pdf_to_own_package_after_approval(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        self.assertEqual(response.status_code, 302)
        upload = FinalResultsCimsVerification.objects.get(package=package)
        self.assertEqual(upload.package_id, package.pk)
        self.assertEqual(upload.parse_status, FinalResultsCimsVerification.PARSE_PARSED)
        self.assertEqual(upload.parsed_section, "1")

    def test_handler_cannot_upload_before_approval(self):
        offering = self._offering(approved=False)
        package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(FinalResultsCimsVerification.objects.filter(package=package).count(), 0)

    def test_handler_cannot_upload_to_another_handlers_package(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer_two)
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        self.assertEqual(response.status_code, 403)

    def test_coordinator_cannot_upload_lecturer_owned_package(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_coord", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        self.assertEqual(response.status_code, 403)

    def test_superuser_can_upload_to_any_package(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer_two)
        self.client.login(username="cims_admin", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(FinalResultsCimsVerification.objects.filter(package=package).count(), 1)

    def test_upload_creates_artifact_and_package_linked_upload(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_sect", password="pass12345")
        self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        upload = FinalResultsCimsVerification.objects.get(package=package)
        artifact = Artifact.objects.get(pk=upload.uploaded_artifact_id)
        self.assertEqual(artifact.artifact_type, CIMS_ARTIFACT_TYPE)

    def test_parse_failure_sets_failed_status(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_sect", password="pass12345")
        self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _invalid_pdf()},
        )
        upload = FinalResultsCimsVerification.objects.get(package=package)
        self.assertEqual(upload.parse_status, FinalResultsCimsVerification.PARSE_FAILED)
        self.assertTrue(upload.parse_error)

    def test_one_section_upload_for_two_section_package_shows_partially_uploaded(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_sect", password="pass12345")
        self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        package.refresh_from_db()
        self.assertEqual(package.status, FinalResultsCimsVerificationPackage.STATUS_PARTIALLY_UPLOADED)
        detail = self.client.get(
            reverse("final_results_cims_package_detail", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertContains(detail, "Partially uploaded")
        self.assertContains(detail, "MISSING_IN_CIMS")

    def test_complete_matching_uploads_set_package_matched(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        artifact_one = Artifact.objects.create(
            artifact_type=CIMS_ARTIFACT_TYPE,
            workflow=offering.workflow,
            uploaded_by=self.section_lecturer,
            file="one.pdf",
            original_name="one.pdf",
        )
        artifact_two = Artifact.objects.create(
            artifact_type=CIMS_ARTIFACT_TYPE,
            workflow=offering.workflow,
            uploaded_by=self.section_lecturer,
            file="two.pdf",
            original_name="two.pdf",
        )
        FinalResultsCimsVerification.objects.create(
            package=package,
            offering=offering,
            uploaded_artifact=artifact_one,
            uploaded_by=self.section_lecturer,
            parsed_section="1",
            parse_status=FinalResultsCimsVerification.PARSE_PARSED,
            extracted_summary_json={"section": "1", "parse_method": "table"},
            extracted_rows_json=[self._parsed_upload_row("S1", section="1")],
        )
        FinalResultsCimsVerification.objects.create(
            package=package,
            offering=offering,
            uploaded_artifact=artifact_two,
            uploaded_by=self.section_lecturer,
            parsed_section="2",
            parse_status=FinalResultsCimsVerification.PARSE_PARSED,
            extracted_summary_json={"section": "2", "parse_method": "table"},
            extracted_rows_json=[self._parsed_upload_row("S2", section="2")],
        )
        refresh_cims_package_comparison(package)
        package.refresh_from_db()
        self.assertEqual(package.status, FinalResultsCimsVerificationPackage.STATUS_MATCHED)

    def test_legacy_upload_without_package_remains_valid(self):
        offering = self._offering()
        legacy = FinalResultsCimsVerification.objects.create(
            offering=offering,
            uploaded_artifact=Artifact.objects.create(
                artifact_type=CIMS_ARTIFACT_TYPE,
                workflow=offering.workflow,
                uploaded_by=self.coordinator,
                file="legacy.pdf",
                original_name="legacy.pdf",
            ),
            uploaded_by=self.coordinator,
            status=FinalResultsCimsVerification.STATUS_UPLOADED_PENDING_REVIEW,
            extracted_summary_json={"blocked": True},
        )
        self.client.login(username="cims_coord", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Legacy offering-level uploads")
        self.assertIsNone(legacy.package_id)

    def test_upload_writes_audit_actions_without_student_names(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_sect", password="pass12345")
        self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        for action in (
            "FINAL_RESULTS_CIMS_PDF_UPLOADED",
            "FINAL_RESULTS_CIMS_PARSED",
            "FINAL_RESULTS_CIMS_COMPARISON_COMPLETED",
        ):
            log = AuditLog.objects.get(
                entity_type="FinalResultsOffering",
                entity_id=str(offering.pk),
                action=action,
            )
            payload = str(log.after or "")
            self.assertNotIn("Student ", payload)

    def test_legacy_detail_redirects_handler_to_package(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.get(reverse("final_results_cims_verification_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.url,
            reverse("final_results_cims_package_detail", kwargs={"pk": offering.pk, "package_id": package.pk}),
        )

    def test_legacy_upload_redirects_handler_to_package(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_verification_upload", kwargs={"pk": offering.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.url,
            reverse("final_results_cims_package_detail", kwargs={"pk": offering.pk, "package_id": package.pk}),
        )

    def test_upload_button_hidden_before_approval(self):
        offering = self._offering(approved=False)
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "CIMS marks verification")

    def test_get_or_create_reuses_existing_package(self):
        offering = self._offering()
        first, created_first = get_or_create_cims_package(offering, self.section_lecturer)
        second, created_second = get_or_create_cims_package(offering, self.section_lecturer)
        self.assertTrue(created_first)
        self.assertFalse(created_second)
        self.assertEqual(first.pk, second.pk)


class CimsPackageSubmitTests(CimsPackageVerificationTests):
    def _matched_package(self, offering=None):
        offering = offering or self._offering()
        package = self._package_for(offering, self.section_lecturer)
        artifact_one = Artifact.objects.create(
            artifact_type=CIMS_ARTIFACT_TYPE,
            workflow=offering.workflow,
            uploaded_by=self.section_lecturer,
            file="one.pdf",
            original_name="one.pdf",
        )
        artifact_two = Artifact.objects.create(
            artifact_type=CIMS_ARTIFACT_TYPE,
            workflow=offering.workflow,
            uploaded_by=self.section_lecturer,
            file="two.pdf",
            original_name="two.pdf",
        )
        FinalResultsCimsVerification.objects.create(
            package=package,
            offering=offering,
            uploaded_artifact=artifact_one,
            uploaded_by=self.section_lecturer,
            parsed_section="1",
            parse_status=FinalResultsCimsVerification.PARSE_PARSED,
            extracted_summary_json={"section": "1", "parse_method": "table"},
            extracted_rows_json=[self._parsed_upload_row("S1", section="1")],
        )
        FinalResultsCimsVerification.objects.create(
            package=package,
            offering=offering,
            uploaded_artifact=artifact_two,
            uploaded_by=self.section_lecturer,
            parsed_section="2",
            parse_status=FinalResultsCimsVerification.PARSE_PARSED,
            extracted_summary_json={"section": "2", "parse_method": "table"},
            extracted_rows_json=[self._parsed_upload_row("S2", section="2")],
        )
        refresh_cims_package_comparison(package)
        package.refresh_from_db()
        return offering, package

    def test_matched_handler_package_can_be_submitted(self):
        offering, package = self._matched_package()
        self.assertEqual(package.status, FinalResultsCimsVerificationPackage.STATUS_MATCHED)
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(response.status_code, 302)
        package.refresh_from_db()
        self.assertEqual(package.status, FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD)
        self.assertEqual(package.submitted_to_ac_head_by_id, self.section_lecturer.id)
        self.assertIsNotNone(package.submitted_to_ac_head_at)

    def test_submit_creates_audit_entry_without_student_names(self):
        offering, package = self._matched_package()
        self.client.login(username="cims_sect", password="pass12345")
        self.client.post(
            reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        log = AuditLog.objects.get(
            entity_type="FinalResultsOffering",
            entity_id=str(offering.pk),
            action="FINAL_RESULTS_CIMS_PACKAGE_SUBMITTED_TO_AC_HEAD",
        )
        payload = str(log.after or "")
        self.assertNotIn("Student ", payload)
        self.assertIn(str(package.pk), payload)

    def test_submit_does_not_change_offering_approval_status(self):
        offering, package = self._matched_package()
        approval_before = offering.approval_status
        self.client.login(username="cims_sect", password="pass12345")
        self.client.post(
            reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        offering.refresh_from_db()
        self.assertEqual(offering.approval_status, approval_before)

    def test_partially_uploaded_package_cannot_be_submitted(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_sect", password="pass12345")
        self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        package.refresh_from_db()
        self.assertEqual(package.status, FinalResultsCimsVerificationPackage.STATUS_PARTIALLY_UPLOADED)
        response = self.client.post(
            reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(response.status_code, 403)

    def test_differences_found_package_cannot_be_submitted(self):
        offering, package = self._matched_package()
        package.comparison_summary_json = {
            **package.comparison_summary_json,
            "can_submit_to_ac_head": False,
            "mismatch_count": 1,
            "package_status": FinalResultsCimsVerificationPackage.STATUS_DIFFERENCES_FOUND,
        }
        package.status = FinalResultsCimsVerificationPackage.STATUS_DIFFERENCES_FOUND
        package.save(update_fields=["status", "comparison_summary_json", "updated_at"])
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(response.status_code, 403)

    def test_not_uploaded_package_cannot_be_submitted(self):
        offering = self._offering()
        package = self._package_for(offering, self.section_lecturer)
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(response.status_code, 403)

    def test_non_handler_cannot_submit(self):
        offering, package = self._matched_package()
        self.client.login(username="cims_sect2", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(response.status_code, 403)

    def test_coordinator_cannot_submit_lecturer_package(self):
        offering, package = self._matched_package()
        self.client.login(username="cims_coord", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(response.status_code, 403)

    def test_pc_and_hou_cannot_submit(self):
        offering, package = self._matched_package()
        for username in ("cims_pc", "cims_hou"):
            with self.subTest(username=username):
                self.client.login(username=username, password="pass12345")
                response = self.client.post(
                    reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
                )
                self.assertEqual(response.status_code, 403)

    def test_cross_branch_user_cannot_submit(self):
        offering, package = self._matched_package()
        self.client.login(username="cims_cross", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(response.status_code, 403)

    def test_already_submitted_package_cannot_be_resubmitted(self):
        offering, package = self._matched_package()
        self.client.login(username="cims_sect", password="pass12345")
        self.client.post(
            reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        response = self.client.post(
            reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(response.status_code, 403)

    def test_handler_cannot_upload_after_submit(self):
        offering, package = self._matched_package()
        self.client.login(username="cims_sect", password="pass12345")
        self.client.post(
            reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        response = self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(FinalResultsCimsVerification.objects.filter(package=package).count(), 2)

    def test_superuser_cannot_upload_after_submit(self):
        offering, package = self._matched_package()
        submit_cims_package_to_ac_head(package, self.section_lecturer)
        self.client.login(username="cims_admin", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        self.assertEqual(response.status_code, 403)

    def test_upload_form_hidden_after_submitted(self):
        offering, package = self._matched_package()
        submit_cims_package_to_ac_head(package, self.section_lecturer)
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.get(
            reverse("final_results_cims_package_detail", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Submitted to AC Head")
        self.assertNotContains(response, 'type="submit">Upload CIMS PDF')
        self.assertNotContains(response, 'type="submit">Submit to AC Head')

    def test_refresh_does_not_overwrite_submitted_package_evidence(self):
        offering, package = self._matched_package()
        submit_cims_package_to_ac_head(package, self.section_lecturer)
        package.refresh_from_db()
        frozen_summary = dict(package.comparison_summary_json)
        frozen_rows = list(package.comparison_rows_json)
        frozen_compared_at = package.compared_at
        frozen_status = package.status

        package.uploads.all().delete()
        refresh_cims_package_comparison(package)
        package.refresh_from_db()

        self.assertEqual(package.status, frozen_status)
        self.assertEqual(package.comparison_summary_json, frozen_summary)
        self.assertEqual(package.comparison_rows_json, frozen_rows)
        self.assertEqual(package.compared_at, frozen_compared_at)

    def test_upload_still_works_before_submission(self):
        offering, package = self._matched_package()
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(FinalResultsCimsVerification.objects.filter(package=package).count(), 3)

    def test_submit_shows_button_on_matched_package_detail(self):
        offering, package = self._matched_package()
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.get(
            reverse("final_results_cims_package_detail", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertContains(response, 'type="submit">Submit to AC Head')


class CimsAcHeadTableTests(CimsPackageSubmitTests):
    CIMS_UNIT = "Engineering Computing"

    @classmethod
    def _ensure_assessment_committee_definition(cls):
        return CommitteeDefinition.objects.get_or_create(
            key="ASSESSMENT_COMMITTEE",
            defaults={
                "display_name": "Assessment Committee",
                "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
                "default_scope_level": "UNIT",
                "sort_order": 100,
            },
        )[0]

    @classmethod
    def _create_ac_head_user(cls, username: str, *, unit: str | None = None, branch: str = UtasBranch.MUSCAT):
        unit = unit or cls.CIMS_UNIT
        role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
        user = User.objects.create_user(username=username, email=f"{username}@cims.test", password="pass12345")
        profile = StaffProfile.objects.create(
            user=user,
            name=username,
            email=f"{username}@cims.test",
            role=role,
            unit=unit,
            department="Engineering & Technology",
            branch=branch,
        )
        definition = cls._ensure_assessment_committee_definition()
        committee, _ = Committee.objects.get_or_create(
            name=f"Assessment Committee {branch} {unit}",
            scope_level="UNIT",
            branch=branch,
            unit=unit,
            department="",
            defaults={"definition": definition, "active": True},
        )
        if committee.definition_id is None:
            committee.definition = definition
            committee.save(update_fields=["definition"])
        CommitteeMembership.objects.get_or_create(
            committee=committee,
            staff_profile=profile,
            defaults={"role": "HEAD"},
        )
        return user

    def _submitted_package(self, offering=None):
        offering, package = self._matched_package(offering=offering)
        submit_cims_package_to_ac_head(package, self.section_lecturer)
        package.refresh_from_db()
        return offering, package

    def test_ac_head_sees_submitted_package_in_table(self):
        offering, package = self._submitted_package()
        ac_head = self._create_ac_head_user("cims_ac_head_table")
        self.client.login(username="cims_ac_head_table", password="pass12345")
        response = self.client.get(reverse("final_results_cims_ac_head_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, offering.course.code)
        self.assertContains(response, "cims_sect")
        self.assertContains(response, str(package.comparison_summary_json.get("matched_count", 0)))

    def test_ac_head_does_not_see_non_submitted_packages(self):
        offering, package = self._matched_package()
        self._create_ac_head_user("cims_ac_head_nonsub")
        self.client.login(username="cims_ac_head_nonsub", password="pass12345")
        response = self.client.get(reverse("final_results_cims_ac_head_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, offering.course.code)

    def test_ac_head_cannot_see_cross_branch_submitted_packages(self):
        offering = self._offering()
        offering.branch = UtasBranch.SOHAR
        offering.save(update_fields=["branch"])
        sohar_course_code = offering.course.code
        self._submitted_package(offering=offering)
        self._create_ac_head_user("cims_ac_head_xbranch")
        self.client.login(username="cims_ac_head_xbranch", password="pass12345")
        response = self.client.get(reverse("final_results_cims_ac_head_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, sohar_course_code)

    def test_ac_head_unit_scope_is_enforced(self):
        offering, package = self._submitted_package()
        self._create_ac_head_user("cims_ac_head_wrong_unit", unit="Computer Engineering")
        self.client.login(username="cims_ac_head_wrong_unit", password="pass12345")
        response = self.client.get(reverse("final_results_cims_ac_head_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, offering.course.code)

    def test_superuser_sees_submitted_packages(self):
        offering, _package = self._submitted_package()
        self.client.login(username="cims_admin", password="pass12345")
        response = self.client.get(reverse("final_results_cims_ac_head_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, offering.course.code)

    def test_superuser_sees_branch_filter(self):
        self._submitted_package()
        self.client.login(username="cims_admin", password="pass12345")
        response = self.client.get(reverse("final_results_cims_ac_head_list"))
        self.assertContains(response, "filter-branch")

    def test_lecturer_cannot_access_ac_head_table(self):
        self._submitted_package()
        self.client.login(username="cims_sect", password="pass12345")
        response = self.client.get(reverse("final_results_cims_ac_head_list"))
        self.assertEqual(response.status_code, 403)

    def test_pc_cannot_access_ac_head_table(self):
        self._submitted_package()
        self.client.login(username="cims_pc", password="pass12345")
        response = self.client.get(reverse("final_results_cims_ac_head_list"))
        self.assertEqual(response.status_code, 403)

    def test_hou_cannot_access_ac_head_table(self):
        self._submitted_package()
        self.client.login(username="cims_hou", password="pass12345")
        response = self.client.get(reverse("final_results_cims_ac_head_list"))
        self.assertEqual(response.status_code, 403)

    def test_ac_head_can_view_submitted_package_detail_read_only(self):
        offering, package = self._submitted_package()
        self._create_ac_head_user("cims_ac_head_detail")
        self.client.login(username="cims_ac_head_detail", password="pass12345")
        response = self.client.get(
            reverse("final_results_cims_package_detail", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Submitted to AC Head")
        self.assertContains(response, "read-only AC Head access")

    def test_ac_head_cannot_upload_or_submit_package(self):
        offering, package = self._submitted_package()
        self._create_ac_head_user("cims_ac_head_actions")
        self.client.login(username="cims_ac_head_actions", password="pass12345")
        upload_response = self.client.post(
            reverse("final_results_cims_package_upload", kwargs={"pk": offering.pk, "package_id": package.pk}),
            data={"pdf_file": _fixture_pdf()},
        )
        self.assertEqual(upload_response.status_code, 403)
        submit_response = self.client.post(
            reverse("final_results_cims_package_submit", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(submit_response.status_code, 403)

    def test_ac_head_table_shows_handler_sections_counts_and_submitted_at(self):
        offering, package = self._submitted_package()
        self._create_ac_head_user("cims_ac_head_cols")
        self.client.login(username="cims_ac_head_cols", password="pass12345")
        response = self.client.get(reverse("final_results_cims_ac_head_list"))
        self.assertContains(response, "1, 2")
        self.assertContains(response, str(package.uploads.count()))
        self.assertContains(response, str(package.comparison_summary_json.get("matched_count", 0)))

    def test_empty_state_when_no_packages_in_scope(self):
        self._create_ac_head_user("cims_ac_head_empty")
        self.client.login(username="cims_ac_head_empty", password="pass12345")
        response = self.client.get(reverse("final_results_cims_ac_head_list"))
        self.assertContains(response, "No submitted CIMS verification packages are available.")

    def test_coordinator_package_view_unchanged_after_ac_head_work(self):
        offering, package = self._submitted_package()
        self.client.login(username="cims_coord", password="pass12345")
        response = self.client.get(
            reverse("final_results_cims_package_detail", kwargs={"pk": offering.pk, "package_id": package.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Submitted to AC Head")
        self.assertNotContains(response, 'type="submit">Upload CIMS PDF')

    def test_visible_packages_queryset_excludes_matched_only(self):
        offering, package = self._matched_package()
        ac_head = self._create_ac_head_user("cims_ac_head_qs")
        visible = visible_cims_packages_for_ac_head(ac_head)
        self.assertEqual(visible.count(), 0)
        submit_cims_package_to_ac_head(package, self.section_lecturer)
        visible = visible_cims_packages_for_ac_head(ac_head)
        self.assertEqual(visible.count(), 1)
