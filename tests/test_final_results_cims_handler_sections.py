"""CGA-CIMS-R7C1: CIMS handler section assignment helpers."""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.final_results.cims_handler_sections import (
    assigned_sections_for_handler,
    get_cims_handler_section_map,
    offering_cims_section_labels,
)
from apps.final_results.models import FinalResultsOffering, FinalResultsRosterEntry
from apps.final_results.services import sync_section_contributions
from apps.workflows.models import WorkflowInstance

User = get_user_model()


class CimsHandlerSectionsFixtureMixin:
    @classmethod
    def _setup_users_and_cdp(cls):
        cls.course = Course.objects.create(
            code="EGCO4600",
            title="CIMS Handler Sections Course",
            active=True,
            course_type=2,
        )
        cls.coordinator = User.objects.create_user(
            username="cims_hs_coord",
            email="cims.hs.coord@example.com",
            password="pass-coord",
        )
        cls.lecturer_one = User.objects.create_user(
            username="cims_hs_lec1",
            email="cims.hs.lec1@example.com",
            password="pass-lec1",
        )
        cls.lecturer_two = User.objects.create_user(
            username="cims_hs_lec2",
            email="cims.hs.lec2@example.com",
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
    def _offering(cls, *, source_cdp=None, created_by=None):
        created_by = created_by or cls.coordinator
        wf = WorkflowInstance.objects.create(
            workflow_type="FINAL_RESULTS",
            status="IN_PROGRESS",
            context={},
            created_by=created_by,
        )
        return FinalResultsOffering.objects.create(
            course=cls.course,
            semester="Spring",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            source_cdp=source_cdp,
            workflow=wf,
            created_by=created_by,
        )

    @classmethod
    def _offering_with_roster(cls):
        offering = cls._offering(source_cdp=cls.cdp)
        for section, student_number in (("1", "S1"), ("2", "S2"), ("3", "S3"), ("4", "S4")):
            FinalResultsRosterEntry.objects.create(
                offering=offering,
                student_number=student_number,
                student_name=f"Student {student_number}",
                section_number=section,
            )
        sync_section_contributions(offering)
        return offering


class CimsHandlerSectionsTests(CimsHandlerSectionsFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._setup_users_and_cdp()

    def test_offering_cims_section_labels_union(self):
        offering = self._offering_with_roster()
        labels = offering_cims_section_labels(offering)
        self.assertEqual(labels, ["1", "2", "3", "4"])

    def test_contribution_lecturer_owns_assigned_sections(self):
        offering = self._offering_with_roster()
        handler_map = get_cims_handler_section_map(offering)
        self.assertEqual(handler_map[self.lecturer_one], ["1", "2"])
        self.assertEqual(handler_map[self.lecturer_two], ["3"])

    def test_coordinator_owns_unassigned_roster_sections(self):
        offering = self._offering_with_roster()
        handler_map = get_cims_handler_section_map(offering)
        self.assertEqual(handler_map[self.coordinator], ["4"])

    def test_assigned_sections_for_handler(self):
        offering = self._offering_with_roster()
        self.assertEqual(assigned_sections_for_handler(offering, self.lecturer_one), ["1", "2"])
        self.assertEqual(assigned_sections_for_handler(offering, self.coordinator), ["4"])
        self.assertEqual(assigned_sections_for_handler(offering, self.lecturer_two), ["3"])

    def test_one_lecturer_can_own_multiple_sections(self):
        offering = self._offering_with_roster()
        sections = assigned_sections_for_handler(offering, self.lecturer_one)
        self.assertEqual(len(sections), 2)
        self.assertIn("1", sections)
        self.assertIn("2", sections)

    def test_legacy_single_section_fallback(self):
        offering = self._offering(source_cdp=None)
        FinalResultsRosterEntry.objects.create(
            offering=offering,
            student_number="LEG1",
            student_name="Legacy Student",
            section_number="",
        )
        labels = offering_cims_section_labels(offering)
        self.assertEqual(labels, ["1"])
        handler_map = get_cims_handler_section_map(offering)
        self.assertEqual(handler_map[self.coordinator], ["1"])

    def test_unknown_handler_returns_empty_sections(self):
        offering = self._offering_with_roster()
        outsider = User.objects.create_user(username="cims_hs_out", password="pass")
        self.assertEqual(assigned_sections_for_handler(offering, outsider), [])
