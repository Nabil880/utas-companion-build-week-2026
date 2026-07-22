"""CGA-CIMS-R7C2A: handler verification package model and services."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TestCase

from apps.accounts.utas_branches import UtasBranch
from apps.artifacts.models import Artifact
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.final_results.cims_packages import (
    ensure_cims_packages_for_offering,
    get_or_create_cims_package,
    package_missing_sections,
    package_uploaded_sections,
    refresh_cims_package_comparison,
)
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


class CimsPackagesFixtureMixin:
    @classmethod
    def _setup_users_and_cdp(cls):
        cls.course = Course.objects.create(
            code="EGCO4700",
            title="CIMS Packages Course",
            active=True,
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
            pass_grade="C",
        )
        cls.coordinator = User.objects.create_user(
            username="cims_pkg_coord",
            email="cims.pkg.coord@example.com",
            password="pass-coord",
        )
        cls.lecturer_one = User.objects.create_user(
            username="cims_pkg_lec1",
            email="cims.pkg.lec1@example.com",
            password="pass-lec1",
        )
        cls.lecturer_two = User.objects.create_user(
            username="cims_pkg_lec2",
            email="cims.pkg.lec2@example.com",
            password="pass-lec2",
        )
        cls.cdp = CDPDocument.objects.create(
            owner=cls.coordinator,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={
                "faculty": [
                    {
                        "name": "Lecturer One",
                        "email": cls.lecturer_one.email,
                        "schedule": [
                            {"section": "01", "days": "Sun", "time": "09:00"},
                            {"section": "02", "days": "Mon", "time": "10:00"},
                        ],
                    },
                    {
                        "name": "Lecturer Two",
                        "email": cls.lecturer_two.email,
                        "schedule": [{"section": "03", "days": "Tue", "time": "11:00"}],
                    },
                ],
            },
        )

    @classmethod
    def _offering(cls, *, source_cdp=None, semester="Spring"):
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=cls.coordinator,
        )
        return FinalResultsOffering.objects.create(
            course=cls.course,
            semester=semester,
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            source_cdp=source_cdp,
            workflow=wf,
            created_by=cls.coordinator,
            approval_status=FinalResultsOffering.APPROVAL_APPROVED,
        )

    @classmethod
    def _offering_with_roster(cls):
        offering = cls._offering(source_cdp=cls.cdp)
        students = [
            ("S1", "1", {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}),
            ("S2", "2", {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}),
            ("S3", "3", {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}),
            ("S4", "4", {"test1_mark": 10, "mid_mark": 10, "test2_mark": 10, "final_exam_mark": 40}),
        ]
        ensure_assessment_scheme(offering)
        for student_number, section, _marks in students:
            FinalResultsRosterEntry.objects.create(
                offering=offering,
                student_number=student_number,
                student_name=f"Student {student_number}",
                section_number=section,
            )
        ensure_blank_mark_records_for_offering(offering)
        for student_number, _section, marks in students:
            tm = FinalResultsTheoryMark.objects.get(
                roster_entry__offering=offering,
                roster_entry__student_number=student_number,
            )
            for field, value in marks.items():
                setattr(tm, field, Decimal(str(value)))
            tm.save()
        sync_section_contributions(offering)
        return offering

    @classmethod
    def _artifact(cls, offering, *, name="cims.pdf"):
        return Artifact.objects.create(
            artifact_type="FINAL_RESULTS_CIMS_MARKS_PDF",
            workflow=offering.workflow,
            uploaded_by=cls.coordinator,
            file=name,
            original_name=name,
            metadata={"final_results_offering_id": offering.pk},
        )

    @classmethod
    def _parsed_upload(
        cls,
        *,
        offering,
        package,
        section: str,
        rows: list[dict],
        uploaded_by=None,
    ) -> FinalResultsCimsVerification:
        return FinalResultsCimsVerification.objects.create(
            package=package,
            offering=offering,
            uploaded_artifact=cls._artifact(offering, name=f"section-{section}.pdf"),
            uploaded_by=uploaded_by or cls.coordinator,
            parsed_section=section,
            parse_status=FinalResultsCimsVerification.PARSE_PARSED,
            extracted_summary_json={"section": section, "parse_method": "table"},
            extracted_rows_json=rows,
        )

    @staticmethod
    def _cims_row(student_number: str, *, section: str, marks=70, grade="C+"):
        return {
            "section": section,
            "sno": "1",
            "student_number": student_number,
            "student_name": f"Student {student_number}",
            "department_name": "Engineering",
            "marks": str(marks),
            "result": "P",
            "grade": grade,
            "remarks": "",
        }


class CimsPackageServiceTests(CimsPackagesFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users_and_cdp()
        cls.offering = cls._offering_with_roster()

    def test_get_or_create_cims_package_creates_with_assigned_sections(self):
        package, created = get_or_create_cims_package(self.offering, self.lecturer_one, actor=self.coordinator)
        self.assertTrue(created)
        self.assertEqual(package.assigned_sections_json, ["1", "2"])
        self.assertEqual(package.status, FinalResultsCimsVerificationPackage.STATUS_NOT_UPLOADED)

    def test_get_or_create_reuses_existing_package(self):
        first, created_first = get_or_create_cims_package(self.offering, self.lecturer_one)
        second, created_second = get_or_create_cims_package(self.offering, self.lecturer_one)
        self.assertTrue(created_first)
        self.assertFalse(created_second)
        self.assertEqual(first.pk, second.pk)

    def test_assigned_sections_json_not_silently_overwritten(self):
        package, _created = get_or_create_cims_package(self.offering, self.coordinator)
        package.assigned_sections_json = ["9"]
        package.save(update_fields=["assigned_sections_json"])
        reused, created = get_or_create_cims_package(self.offering, self.coordinator)
        self.assertFalse(created)
        self.assertEqual(reused.assigned_sections_json, ["9"])

    def test_get_or_create_writes_audit_when_actor_provided(self):
        get_or_create_cims_package(self.offering, self.lecturer_two, actor=self.coordinator)
        self.assertTrue(
            AuditLog.objects.filter(
                action="FINAL_RESULTS_CIMS_PACKAGE_CREATED",
                entity_id=str(self.offering.pk),
            ).exists()
        )

    def test_ensure_cims_packages_for_offering_creates_one_per_handler(self):
        packages = ensure_cims_packages_for_offering(self.offering)
        handlers = {package.handler_id for package in packages}
        self.assertEqual(
            handlers,
            {self.lecturer_one.id, self.lecturer_two.id, self.coordinator.id},
        )
        self.assertEqual(FinalResultsCimsVerificationPackage.objects.filter(offering=self.offering).count(), 3)

    def test_coordinator_package_includes_multiple_sections(self):
        package, _ = get_or_create_cims_package(self.offering, self.coordinator)
        self.assertEqual(package.assigned_sections_json, ["4"])

    def test_lecturer_package_includes_multiple_assigned_sections(self):
        package, _ = get_or_create_cims_package(self.offering, self.lecturer_one)
        self.assertEqual(package.assigned_sections_json, ["1", "2"])

    def test_unique_offering_handler_constraint(self):
        FinalResultsCimsVerificationPackage.objects.create(
            offering=self.offering,
            handler=self.lecturer_one,
            assigned_sections_json=["1", "2"],
        )
        with self.assertRaises(IntegrityError):
            FinalResultsCimsVerificationPackage.objects.create(
                offering=self.offering,
                handler=self.lecturer_one,
                assigned_sections_json=["1"],
            )

    def test_refresh_with_no_parsed_uploads_keeps_not_uploaded(self):
        package, _ = get_or_create_cims_package(self.offering, self.lecturer_one)
        refreshed = refresh_cims_package_comparison(package)
        self.assertEqual(refreshed.status, FinalResultsCimsVerificationPackage.STATUS_NOT_UPLOADED)
        self.assertEqual(refreshed.comparison_summary_json.get("package_status"), "NOT_UPLOADED")

    def test_refresh_partial_upload_sets_partially_uploaded(self):
        package, _ = get_or_create_cims_package(self.offering, self.lecturer_one)
        self._parsed_upload(
            offering=self.offering,
            package=package,
            section="1",
            rows=[self._cims_row("S1", section="1")],
        )
        refreshed = refresh_cims_package_comparison(package)
        self.assertEqual(refreshed.status, FinalResultsCimsVerificationPackage.STATUS_PARTIALLY_UPLOADED)
        self.assertEqual(package_missing_sections(refreshed), ["2"])

    def test_refresh_complete_matching_uploads_sets_matched(self):
        package, _ = get_or_create_cims_package(self.offering, self.lecturer_one)
        self._parsed_upload(
            offering=self.offering,
            package=package,
            section="1",
            rows=[self._cims_row("S1", section="1")],
        )
        self._parsed_upload(
            offering=self.offering,
            package=package,
            section="2",
            rows=[self._cims_row("S2", section="2")],
        )
        refreshed = refresh_cims_package_comparison(package)
        self.assertEqual(refreshed.status, FinalResultsCimsVerificationPackage.STATUS_MATCHED)
        self.assertTrue(refreshed.comparison_summary_json.get("can_submit_to_ac_head"))
        self.assertEqual(package_uploaded_sections(refreshed), ["1", "2"])

    def test_upload_row_can_link_to_package(self):
        package, _ = get_or_create_cims_package(self.offering, self.coordinator)
        upload = self._parsed_upload(
            offering=self.offering,
            package=package,
            section="4",
            rows=[self._cims_row("S4", section="4")],
        )
        self.assertEqual(upload.package_id, package.pk)
        self.assertEqual(package.uploads.count(), 1)

    def test_legacy_upload_without_package_remains_valid(self):
        legacy = FinalResultsCimsVerification.objects.create(
            offering=self.offering,
            uploaded_artifact=self._artifact(self.offering, name="legacy.pdf"),
            uploaded_by=self.coordinator,
            status=FinalResultsCimsVerification.STATUS_UPLOADED_PENDING_REVIEW,
            extracted_summary_json={"blocked": True, "pending_official_sample": True},
            comparison_summary_json={"blocked": True},
        )
        self.assertIsNone(legacy.package_id)
        legacy.refresh_from_db()
        self.assertEqual(legacy.status, FinalResultsCimsVerification.STATUS_UPLOADED_PENDING_REVIEW)

    def test_refresh_preserves_submitted_to_ac_head_status(self):
        package, _ = get_or_create_cims_package(self.offering, self.lecturer_two)
        package.status = FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD
        package.save(update_fields=["status"])
        refreshed = refresh_cims_package_comparison(package)
        self.assertEqual(refreshed.status, FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD)
