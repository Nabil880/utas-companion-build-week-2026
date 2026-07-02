"""Phase CGA-2D: CGA report/display naming for course coordinator and lecturers."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.final_results.models import FinalResultsOffering, FinalResultsRosterEntry, FinalResultsTheoryMark
from apps.final_results.reporting import (
    COURSE_COORDINATOR_SIGNATURE_ROLE,
    build_merged_report_context,
    build_theory_marks_report_context,
    report_metadata_values,
)
from apps.final_results.section_access import (
    get_course_coordinator_display_name,
    get_course_lecturer_names_display,
    get_section_lecturer_display_name,
    normalize_section_label,
)
from apps.final_results.services import ensure_assessment_scheme, ensure_blank_mark_records_for_offering, signature_trail_context
from apps.final_results.calculations import calculate_offering_results, summarize_result_distribution
from apps.workflows.models import WorkflowInstance

User = get_user_model()


class ReportNamingFixtureMixin:
    @classmethod
    def _setup_users(cls):
        cls.course = Course.objects.create(
            code="EGCO4900",
            title="Report Naming Course",
            active=True,
            course_type=4,
            unit="Engineering Computing",
            specialization="Software Engineering",
        )
        cls.coordinator = User.objects.create_user(
            username="cga2d_coord",
            email="cga2d.coord@example.com",
            password="pass-coord",
            first_name="Carla",
            last_name="Coordinator",
        )
        cls.lecturer_one = User.objects.create_user(
            username="cga2d_lec1",
            email="cga2d.lec1@example.com",
            password="pass-lec1",
            first_name="Lena",
            last_name="LecturerOne",
        )
        cls.lecturer_two = User.objects.create_user(
            username="cga2d_lec2",
            email="cga2d.lec2@example.com",
            password="pass-lec2",
            first_name="Luke",
            last_name="LecturerTwo",
        )
        cls.creator_not_lecturer = User.objects.create_user(
            username="cga2d_creator",
            email="cga2d.creator@example.com",
            password="pass-creator",
            first_name="Casey",
            last_name="Creator",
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
                        "schedule": [{"section": "01", "days": "Sun", "time": "09:00"}],
                    },
                    {
                        "name": "Lecturer Two",
                        "email": cls.lecturer_two.email,
                        "schedule": [{"section": "02", "days": "Mon", "time": "10:00"}],
                    },
                ],
            },
        )
        cls.cdp_coordinator_only = CDPDocument.objects.create(
            owner=cls.coordinator,
            course_code="EGCO4901",
            course_title="Coordinator Only",
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={"faculty": [{"name": "Coordinator", "email": cls.coordinator.email}]},
        )

    @classmethod
    def _offering(cls, *, created_by=None, source_cdp=None, course=None):
        created_by = created_by or cls.lecturer_one
        course = course or cls.course
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=created_by,
        )
        return FinalResultsOffering.objects.create(
            course=course,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            source_cdp=source_cdp,
            workflow=wf,
            created_by=created_by,
        )

    @classmethod
    def _offering_with_roster(cls, **kwargs):
        offering = cls._offering(**kwargs)
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="S1",
            student_name="Student One",
            section_number="1",
        )
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="S2",
            student_name="Student Two",
            section_number="2",
        )
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        return offering


class SourceCdpReportNamingTests(ReportNamingFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users()

    def test_report_metadata_uses_cdp_owner_as_coordinator_when_created_by_is_lecturer(self):
        offering = self._offering(created_by=self.lecturer_one, source_cdp=self.cdp)
        values = report_metadata_values(offering)
        self.assertEqual(values["course_coordinator_name"], "Carla Coordinator")
        self.assertIn("Lena LecturerOne", values["course_lecturer_names"])
        self.assertIn("Luke LecturerTwo", values["course_lecturer_names"])
        self.assertNotIn("Carla Coordinator", values["course_lecturer_names"])

    def test_created_by_not_used_as_lecturer_when_not_assigned(self):
        offering = self._offering(created_by=self.creator_not_lecturer, source_cdp=self.cdp)
        values = report_metadata_values(offering)
        self.assertNotIn("Casey Creator", values["course_lecturer_names"])
        self.assertEqual(values["course_coordinator_name"], "Carla Coordinator")

    def test_section_lecturer_mapping_normalizes_section_labels(self):
        offering = self._offering(source_cdp=self.cdp)
        self.assertEqual(get_section_lecturer_display_name(offering, "01"), "Lena LecturerOne")
        self.assertEqual(get_section_lecturer_display_name(offering, "1"), "Lena LecturerOne")
        self.assertEqual(get_section_lecturer_display_name(offering, "2"), "Luke LecturerTwo")

    def test_theory_report_rows_include_section_lecturer_name(self):
        offering = self._offering_with_roster(source_cdp=self.cdp)
        context = build_theory_marks_report_context(offering)
        by_section = {
            normalize_section_label(row["roster_entry"].section_number): row["section_lecturer_name"]
            for row in context["rows"]
        }
        self.assertEqual(by_section["1"], "Lena LecturerOne")
        self.assertEqual(by_section["2"], "Luke LecturerTwo")

    def test_merged_report_footer_uses_section_lecturers(self):
        offering = self._offering_with_roster(created_by=self.lecturer_one, source_cdp=self.cdp)
        distribution = summarize_result_distribution(calculate_offering_results(offering))
        context = build_merged_report_context(offering, distribution)
        self.assertIn("Lena LecturerOne", context["approval_footer"]["lecturer_coordinator_name"])
        self.assertEqual(context["approval_footer"]["program_coordinator_name"], "Carla Coordinator")

    def test_coordinator_only_cdp_shows_coordinator_as_lecturer(self):
        course = Course.objects.create(
            code="EGCO4901",
            title="Coordinator Only",
            active=True,
            course_type=4,
            unit="Engineering Computing",
        )
        offering = self._offering(
            created_by=self.coordinator,
            source_cdp=self.cdp_coordinator_only,
            course=course,
        )
        self.assertEqual(get_course_lecturer_names_display(offering), "Carla Coordinator")
        self.assertEqual(get_course_coordinator_display_name(offering), "Carla Coordinator")


class LegacyReportNamingTests(ReportNamingFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users()

    def test_legacy_offering_falls_back_to_created_by(self):
        offering = self._offering(created_by=self.creator_not_lecturer, source_cdp=None)
        values = report_metadata_values(offering)
        self.assertEqual(values["course_coordinator_name"], "Casey Creator")
        self.assertEqual(values["course_lecturer_names"], "Casey Creator")

    def test_legacy_section_lecturer_fallback_is_created_by(self):
        offering = self._offering(created_by=self.creator_not_lecturer, source_cdp=None)
        self.assertEqual(get_section_lecturer_display_name(offering, "1"), "Casey Creator")


class SignatureAndUiNamingTests(ReportNamingFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users()

    def test_signature_trail_uses_course_coordinator_label(self):
        offering = self._offering(source_cdp=self.cdp)
        trail = signature_trail_context(offering)
        self.assertEqual(trail[0]["title"], "Course Coordinator")

    def test_signature_role_constant(self):
        self.assertEqual(COURSE_COORDINATOR_SIGNATURE_ROLE, "Course Coordinator")

    def test_offering_detail_shows_coordinator_and_lecturers(self):
        offering = self._offering_with_roster(created_by=self.lecturer_one, source_cdp=self.cdp)
        self.client.login(username="cga2d_coord", password="pass-coord")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(response, "Course coordinator:")
        self.assertContains(response, "Carla Coordinator")
        self.assertContains(response, "Lena LecturerOne")
        self.assertContains(response, "Luke LecturerTwo")
        self.assertContains(response, "Course Coordinator")
