"""
Projection UI and engine logic use CurriculumPlanCourse.course_type_name as the visible
course-type source of truth (official workbook labels), not legacy requirement_type display.
"""

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.accounts.models import Role, StaffProfile
from apps.advising.models import AdvisingStudentProfile, CurriculumPlan, CurriculumPlanCourse as CPC
from apps.advising.projection_course_labels import (
    OFFICIAL_ELECTIVE_COURSE_TYPE_NAMES,
    OFFICIAL_REQUIRED_COURSE_TYPE_NAMES,
    plan_course_row_is_elective_for_projection,
    projection_state_dict_is_elective_row,
    visible_projection_course_type_label,
)
from apps.advising.projection_review_presentation import _plan_rows_current_level

User = get_user_model()


class VisibleCourseTypeLabelTests(SimpleTestCase):
    def test_prefers_course_type_name_when_legacy_requirement_conflicts(self):
        self.assertEqual(
            visible_projection_course_type_label(
                course_type_name=CPC.COURSE_TYPE_NAME_UNIVERSITY,
                requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
            ),
            CPC.COURSE_TYPE_NAME_UNIVERSITY,
        )
        self.assertEqual(
            visible_projection_course_type_label(
                course_type_name=CPC.COURSE_TYPE_NAME_DEPARTMENT,
                requirement_type=CPC.REQUIREMENT_SUPPORT,
            ),
            CPC.COURSE_TYPE_NAME_DEPARTMENT,
        )

    def test_blank_course_type_shows_blank_without_requirement_type_substitution(self):
        self.assertEqual(
            visible_projection_course_type_label(course_type_name="", requirement_type=CPC.REQUIREMENT_SUPPORT),
            "",
        )
        self.assertEqual(
            visible_projection_course_type_label(course_type_name="", requirement_type=CPC.REQUIREMENT_SPECIALIZATION),
            "",
        )


class ElectiveDetectionByCourseTypeNameTests(TestCase):
    """Official elective types win over wrong legacy requirement_type."""

    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_CT", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(username="ct_adv", email="ct@test.invalid", password="x")
        StaffProfile.objects.create(
            user=cls.advisor,
            name="CT",
            email=cls.advisor.email,
            role=role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        cls.plan = CurriculumPlan.objects.create(
            specialization="Course Type Lab",
            curriculum_version="2026",
            title="CT",
            active=True,
            created_by=cls.advisor,
            updated_by=cls.advisor,
        )

    def test_department_elective_row_not_governed_by_specialization_requirement(self):
        pc = CPC(
            plan=self.plan,
            planned_course_code="DEPTEL1",
            planned_course_title="Dept elective placeholder",
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
            requirement_type=CPC.REQUIREMENT_SPECIALIZATION,
        )
        self.assertTrue(plan_course_row_is_elective_for_projection(pc))

    def test_university_row_not_elective_even_if_legacy_elective_requirement(self):
        pc = CPC(
            plan=self.plan,
            planned_course_code="UNIVREQ",
            planned_course_title="University req",
            level_bucket=CPC.LEVEL_BUCKET_ADV_DIPLOMA,
            semester_in_level=CPC.SEMESTER_IN_LEVEL_1,
            course_type_name=CPC.COURSE_TYPE_NAME_UNIVERSITY,
            requirement_type=CPC.REQUIREMENT_ELECTIVE,
        )
        self.assertFalse(plan_course_row_is_elective_for_projection(pc))

    def test_projection_state_dict_matches_course_type_name(self):
        self.assertTrue(
            projection_state_dict_is_elective_row(
                {"course_type_name": CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_I, "requirement_type": CPC.REQUIREMENT_SPECIALIZATION}
            )
        )
        self.assertFalse(
            projection_state_dict_is_elective_row(
                {"course_type_name": CPC.COURSE_TYPE_NAME_DEPARTMENT, "requirement_type": CPC.REQUIREMENT_ELECTIVE}
            )
        )


class AdvancedDiplomaPresentationRegressionTests(TestCase):
    """
    UNEN3104 / EGCO3130 style rows: workbook Course Type Name must appear in review payloads,
    not legacy Support / Specialization labels.
    """

    @classmethod
    def setUpTestData(cls):
        role, _ = Role.objects.get_or_create(key="LECTURER_ADV_CT", defaults={"name": "Lecturer"})
        cls.advisor = User.objects.create_user(username="adv_ct_adv", email="adv_ct@test.invalid", password="x")
        StaffProfile.objects.create(
            user=cls.advisor,
            name="Adv CT",
            email=cls.advisor.email,
            role=role,
            branch="MUSCAT",
            unit="EECE",
            department="Engineering & Technology",
        )
        cls.student = AdvisingStudentProfile.objects.create(
            advisor=cls.advisor,
            student_id="ADV-CT-1",
            student_name="Adv Dip CT",
            specialization="Computer Engineering",
            academic_level="Advanced Diploma",
            level="Advanced Diploma",
            cumulative_gpa="2.60",
            level_gpa="2.92",
            status_code="ACTIVE",
        )

    def test_plan_rows_payload_uses_official_labels(self):
        rf = [
            {
                "canonical_course_code": "UNEN3104",
                "code": "UNEN3104",
                "title": "PUBLIC SPEAKING",
                "course_type_name": CPC.COURSE_TYPE_NAME_UNIVERSITY,
                "requirement_type": CPC.REQUIREMENT_SUPPORT,
                "course_state": "not_done",
                "resolution": "REQUIRED_REMAINING",
                "rules_bucket": "",
            },
            {
                "canonical_course_code": "EGCO3130",
                "code": "EGCO3130",
                "title": "COMPUTER ORGANIZATION AND ARCHITECTURE",
                "course_type_name": CPC.COURSE_TYPE_NAME_DEPARTMENT,
                "requirement_type": CPC.REQUIREMENT_SPECIALIZATION,
                "course_state": "not_done",
                "resolution": "REQUIRED_REMAINING",
                "rules_bucket": "",
            },
            {
                "canonical_course_code": "EGCO3220",
                "code": "EGCO3220",
                "title": "DIGITAL SIGNAL PROCESSING FOR COMPUTER ENGINEERING",
                "course_type_name": CPC.COURSE_TYPE_NAME_DEPARTMENT,
                "requirement_type": CPC.REQUIREMENT_SPECIALIZATION,
                "course_state": "not_done",
                "resolution": "REQUIRED_REMAINING",
                "rules_bucket": "",
            },
            {
                "canonical_course_code": "EGCO3240",
                "code": "EGCO3240",
                "title": "ADVANCED DIPLOMA PROJECT",
                "course_type_name": CPC.COURSE_TYPE_NAME_DEPARTMENT,
                "requirement_type": CPC.REQUIREMENT_SPECIALIZATION,
                "course_state": "not_done",
                "resolution": "REQUIRED_REMAINING",
                "rules_bucket": "",
            },
            {
                "canonical_course_code": "MATH3121",
                "code": "MATH3121",
                "title": "ENGINEERING MATHEMATICS",
                "course_type_name": CPC.COURSE_TYPE_NAME_DEPARTMENT,
                "requirement_type": CPC.REQUIREMENT_SPECIALIZATION,
                "course_state": "passed",
                "resolution": "PASSED",
                "rules_bucket": "",
            },
        ]
        not_done, passed_lvl, elective_opt = _plan_rows_current_level(
            self.student,
            registered_codes=set(),
            candidate_summary={"rules_first_level_rows": rf},
        )
        nd_labels = " ".join(r.get("requirement_type_label", "") for r in not_done)
        self.assertIn(CPC.COURSE_TYPE_NAME_UNIVERSITY, nd_labels)
        self.assertIn(CPC.COURSE_TYPE_NAME_DEPARTMENT, nd_labels)
        self.assertNotIn("Support", nd_labels)
        self.assertNotIn("Specialization", nd_labels)
        passed_joined = " ".join(r.get("requirement_type_label", "") for r in passed_lvl)
        self.assertIn(CPC.COURSE_TYPE_NAME_DEPARTMENT, passed_joined)

    def test_elective_optional_shows_official_elective_name(self):
        rf = [
            {
                "canonical_course_code": "UNEL3100",
                "code": "UNEL3100",
                "title": "UNIVERSITY ELECTIVE SLOT",
                "course_type_name": CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
                "requirement_type": CPC.REQUIREMENT_ELECTIVE,
                "course_state": "elective_alternative",
                "resolution": "ELECTIVE_OPTION_NOT_NEEDED",
                "rules_bucket": "ADV_UE",
            },
        ]
        _, _, elective_opt = _plan_rows_current_level(
            self.student,
            registered_codes=set(),
            candidate_summary={"rules_first_level_rows": rf},
        )
        self.assertEqual(len(elective_opt), 1)
        self.assertEqual(elective_opt[0]["requirement_type_label"], CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE)


class OfficialSetsSanityTests(SimpleTestCase):
    def test_sets_cover_workbook_taxonomy(self):
        self.assertIn(CPC.COURSE_TYPE_NAME_UNIVERSITY, OFFICIAL_REQUIRED_COURSE_TYPE_NAMES)
        self.assertIn(CPC.COURSE_TYPE_NAME_DEPARTMENT, OFFICIAL_REQUIRED_COURSE_TYPE_NAMES)
        self.assertIn(CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE, OFFICIAL_ELECTIVE_COURSE_TYPE_NAMES)
