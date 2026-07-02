"""Phase CGA-2A: section ownership and course-coordinator identity helpers."""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.final_results.models import FinalResultsOffering, FinalResultsRosterEntry
from apps.final_results.section_access import (
    get_course_coordinator_for_offering,
    get_cdp_assigned_sections_for_user,
    get_cdp_section_lecturer_assignments,
    get_user_cga_allowed_sections,
    normalize_section_label,
    offering_requires_section_contributions,
    user_is_course_coordinator,
    user_may_enter_marks_for_roster_entry,
    user_may_enter_marks_for_section,
    user_may_manage_offering,
)
from apps.final_results.services import user_may_mutate_offering
from apps.workflows.models import WorkflowInstance

User = get_user_model()


class NormalizeSectionLabelTests(TestCase):
    def test_empty_values(self):
        self.assertEqual(normalize_section_label(None), "")
        self.assertEqual(normalize_section_label(""), "")
        self.assertEqual(normalize_section_label("   "), "")

    def test_numeric_normalization(self):
        self.assertEqual(normalize_section_label("01"), "1")
        self.assertEqual(normalize_section_label("001"), "1")
        self.assertEqual(normalize_section_label("1"), "1")
        self.assertEqual(normalize_section_label(" 2 "), "2")

    def test_non_numeric_preserved(self):
        self.assertEqual(normalize_section_label("1A"), "1A")
        self.assertEqual(normalize_section_label("Section B"), "Section B")


class SectionAccessOfferingFixtureMixin:
    @classmethod
    def _users_and_cdp(cls):
        cls.course = Course.objects.create(code="EGCO4500", title="Section Access Course", active=True)
        cls.coordinator = User.objects.create_user(
            username="cga2a_coord",
            email="coord@example.com",
            password="pass-coord",
        )
        cls.lecturer_one = User.objects.create_user(
            username="cga2a_lec1",
            email="lec1@example.com",
            password="pass-lec1",
        )
        cls.lecturer_two = User.objects.create_user(
            username="cga2a_lec2",
            email="lec2@example.com",
            password="pass-lec2",
        )
        cls.signer = User.objects.create_user(
            username="cga2a_signer",
            email="signer@example.com",
            password="pass-signer",
        )
        cls.days_only = User.objects.create_user(
            username="cga2a_days",
            email="daysonly@example.com",
            password="pass-days",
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
                    {"name": "Coordinator", "email": cls.coordinator.email},
                    {
                        "name": "Lecturer One",
                        "email": cls.lecturer_one.email,
                        "schedule": [{"section": "01", "days": "Sun", "time": "09:00"}],
                    },
                    {
                        "name": "Lecturer Two",
                        "email": cls.lecturer_two.email,
                        "schedule": [
                            {"section": "02", "days": "Mon", "time": "10:00"},
                            {"section": "03", "days": "Wed", "time": "11:00"},
                        ],
                    },
                    {
                        "name": "Days Only",
                        "email": cls.days_only.email,
                        "schedule": [{"section": "", "days": "Thu", "time": "12:00"}],
                    },
                ],
                "prepared_by": [
                    {
                        "staff_user_id": str(cls.signer.id),
                        "staff_name": "Prepared By Signer",
                    }
                ],
            },
        )

    @classmethod
    def _offering(cls, *, created_by, source_cdp=None):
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


class CoordinatorIdentityTests(SectionAccessOfferingFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._users_and_cdp()

    def test_coordinator_from_source_cdp_owner(self):
        offering = self._offering(created_by=self.lecturer_one, source_cdp=self.cdp)
        self.assertEqual(get_course_coordinator_for_offering(offering), self.coordinator)

    def test_coordinator_legacy_fallback_created_by(self):
        offering = self._offering(created_by=self.coordinator, source_cdp=None)
        self.assertEqual(get_course_coordinator_for_offering(offering), self.coordinator)

    def test_user_is_course_coordinator(self):
        offering = self._offering(created_by=self.lecturer_one, source_cdp=self.cdp)
        self.assertTrue(user_is_course_coordinator(self.coordinator, offering))
        self.assertFalse(user_is_course_coordinator(self.lecturer_one, offering))


class ManageOfferingTests(SectionAccessOfferingFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._users_and_cdp()
        cls.superuser = User.objects.create_superuser(
            username="cga2a_admin",
            email="admin@example.com",
            password="pass-admin",
        )

    def test_coordinator_manages_even_when_not_created_by(self):
        offering = self._offering(created_by=self.lecturer_one, source_cdp=self.cdp)
        self.assertTrue(user_may_manage_offering(self.coordinator, offering))

    def test_superuser_manages(self):
        offering = self._offering(created_by=self.lecturer_one, source_cdp=self.cdp)
        self.assertTrue(user_may_manage_offering(self.superuser, offering))

    def test_created_by_manages_legacy_offering_without_source_cdp(self):
        offering = self._offering(created_by=self.lecturer_one, source_cdp=None)
        self.assertTrue(user_may_manage_offering(self.lecturer_one, offering))

    def test_created_by_does_not_manage_source_cdp_offering_when_not_coordinator(self):
        offering = self._offering(created_by=self.lecturer_one, source_cdp=self.cdp)
        self.assertFalse(user_may_manage_offering(self.lecturer_one, offering))

    def test_user_may_mutate_offering_unchanged_for_creator(self):
        offering = self._offering(created_by=self.lecturer_one, source_cdp=self.cdp)
        self.assertTrue(user_may_mutate_offering(self.lecturer_one, offering))
        self.assertFalse(user_may_mutate_offering(self.coordinator, offering))


class CdpAssignedSectionsTests(SectionAccessOfferingFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._users_and_cdp()

    def test_scheduled_lecturer_gets_normalized_section(self):
        sections = get_cdp_assigned_sections_for_user(self.lecturer_one, self.cdp)
        self.assertEqual(sections, frozenset({"1"}))

    def test_multiple_sections_union(self):
        sections = get_cdp_assigned_sections_for_user(self.lecturer_two, self.cdp)
        self.assertEqual(sections, frozenset({"2", "3"}))

    def test_days_only_faculty_gets_empty_set(self):
        self.assertEqual(get_cdp_assigned_sections_for_user(self.days_only, self.cdp), frozenset())

    def test_signature_only_staff_gets_empty_set(self):
        self.assertEqual(get_cdp_assigned_sections_for_user(self.signer, self.cdp), frozenset())


class CdpSectionLecturerAssignmentsTests(SectionAccessOfferingFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._users_and_cdp()

    def test_returns_section_to_lecturer_map(self):
        assignments = get_cdp_section_lecturer_assignments(self.cdp)
        self.assertEqual(assignments["1"], self.lecturer_one)
        self.assertEqual(assignments["2"], self.lecturer_two)
        self.assertEqual(assignments["3"], self.lecturer_two)

    def test_excludes_coordinator(self):
        cdp = CDPDocument.objects.create(
            owner=self.coordinator,
            course_code="EGCO4501",
            course_title="Coord Section",
            semester="Fall",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={
                "faculty": [
                    {
                        "name": "Coordinator",
                        "email": self.coordinator.email,
                        "schedule": [{"section": "01", "days": "Sun", "time": "09:00"}],
                    },
                ],
            },
        )
        self.assertEqual(get_cdp_section_lecturer_assignments(cdp), {})

    def test_excludes_signature_staff(self):
        cdp = CDPDocument.objects.create(
            owner=self.coordinator,
            course_code="EGCO4502",
            course_title="Signer Section",
            semester="Fall",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={
                "faculty": [
                    {
                        "name": "Signer",
                        "email": self.signer.email,
                        "schedule": [{"section": "01", "days": "Sun", "time": "09:00"}],
                    },
                ],
                "prepared_by": [{"staff_user_id": str(self.signer.id), "staff_name": "Signer"}],
            },
        )
        self.assertEqual(get_cdp_section_lecturer_assignments(cdp), {})

    def test_duplicate_section_keeps_first_assignment(self):
        cdp = CDPDocument.objects.create(
            owner=self.coordinator,
            course_code="EGCO4503",
            course_title="Dup Section",
            semester="Fall",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={
                "faculty": [
                    {
                        "name": "First",
                        "email": self.lecturer_one.email,
                        "schedule": [{"section": "01", "days": "Sun", "time": "09:00"}],
                    },
                    {
                        "name": "Second",
                        "email": self.lecturer_two.email,
                        "schedule": [{"section": "01", "days": "Mon", "time": "10:00"}],
                    },
                ],
            },
        )
        assignments = get_cdp_section_lecturer_assignments(cdp)
        self.assertEqual(len(assignments), 1)
        self.assertEqual(assignments["1"], self.lecturer_one)


class OfferingRequiresSectionContributionsTests(SectionAccessOfferingFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._users_and_cdp()

    def test_true_when_non_coordinator_section_lecturers_exist(self):
        offering = self._offering(created_by=self.coordinator, source_cdp=self.cdp)
        self.assertTrue(offering_requires_section_contributions(offering))

    def test_false_for_legacy_manual_offering(self):
        offering = self._offering(created_by=self.coordinator, source_cdp=None)
        self.assertFalse(offering_requires_section_contributions(offering))

    def test_false_when_no_explicit_section_lecturers(self):
        cdp = CDPDocument.objects.create(
            owner=self.coordinator,
            course_code="EGCO4504",
            course_title="No Lecturers",
            semester="Fall",
            academic_year="2025-26",
            branch=UtasBranch.MUSCAT,
            status="APPROVED",
            data={"faculty": [{"name": "Coordinator", "email": self.coordinator.email}]},
        )
        offering = self._offering(created_by=self.coordinator, source_cdp=cdp)
        self.assertFalse(offering_requires_section_contributions(offering))


class MarksAccessTests(SectionAccessOfferingFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls._users_and_cdp()
        cls.offering = cls._offering(created_by=cls.coordinator, source_cdp=cls.cdp)

    def test_allowed_sections_for_lecturer_and_manager(self):
        self.assertEqual(get_user_cga_allowed_sections(self.lecturer_one, self.offering), frozenset({"1"}))
        self.assertIsNone(get_user_cga_allowed_sections(self.coordinator, self.offering))

    def test_lecturer_may_enter_assigned_section_only(self):
        self.assertTrue(user_may_enter_marks_for_section(self.lecturer_one, self.offering, "01"))
        self.assertTrue(user_may_enter_marks_for_section(self.lecturer_one, self.offering, "1"))
        self.assertFalse(user_may_enter_marks_for_section(self.lecturer_one, self.offering, "2"))

    def test_manager_may_enter_all_sections(self):
        self.assertTrue(user_may_enter_marks_for_section(self.coordinator, self.offering, "1"))
        self.assertTrue(user_may_enter_marks_for_section(self.coordinator, self.offering, "2"))

    def test_roster_entry_section_normalization(self):
        row_sec1 = FinalResultsRosterEntry(
            offering=self.offering,
            student_number="S1",
            student_name="A",
            section_number="1",
        )
        row_sec2 = FinalResultsRosterEntry(
            offering=self.offering,
            student_number="S2",
            student_name="B",
            section_number="2",
        )
        row_blank = FinalResultsRosterEntry(
            offering=self.offering,
            student_number="S3",
            student_name="C",
            section_number="",
        )
        self.assertTrue(user_may_enter_marks_for_roster_entry(self.lecturer_one, self.offering, row_sec1))
        self.assertFalse(user_may_enter_marks_for_roster_entry(self.lecturer_one, self.offering, row_sec2))
        self.assertFalse(user_may_enter_marks_for_roster_entry(self.lecturer_one, self.offering, row_blank))
        self.assertTrue(user_may_enter_marks_for_roster_entry(self.coordinator, self.offering, row_blank))
