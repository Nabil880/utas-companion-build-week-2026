"""Unit tests for EECE workbook → curriculum row mapping helpers."""

from django.test import SimpleTestCase

from apps.catalog.eece_workbook import (
    CurriculumRow,
    effective_workbook_course_type_name,
    normalize_semester_in_level,
)


class EffectiveCourseTypeNameTests(SimpleTestCase):
    def test_bachelor_department_elective_i_maps_by_semester(self):
        base_row = CurriculumRow(
            sheet="EP",
            code="EGCO4160",
            title="Elective A",
            course_type_name="Department Elective I",
            study_level="Bachelor",
            semester="Semester 1",
            credit_hours=3,
            prerequisite_code="",
            corequisite_code="",
        )
        self.assertEqual(
            effective_workbook_course_type_name(base_row, level_bucket="Bachelor", sem_key="SEM1"),
            "Department Elective II",
        )
        row_s2 = CurriculumRow(
            sheet="EP",
            code="EGCO4260",
            title="Elective B",
            course_type_name="Department Elective I",
            study_level="Bachelor",
            semester="Semester 2",
            credit_hours=3,
            prerequisite_code="",
            corequisite_code="",
        )
        self.assertEqual(
            effective_workbook_course_type_name(row_s2, level_bucket="Bachelor", sem_key="SEM2"),
            "Department Elective III",
        )

    def test_advanced_diploma_semester_2_keeps_department_elective_i(self):
        r = CurriculumRow(
            sheet="EP",
            code="XXXX1000",
            title="Adv dip elective",
            course_type_name="Department Elective I",
            study_level="Advanced Diploma",
            semester="Semester 2",
            credit_hours=3,
            prerequisite_code="",
            corequisite_code="",
        )
        self.assertEqual(
            effective_workbook_course_type_name(r, level_bucket="Advanced Diploma", sem_key="SEM2"),
            "Department Elective I",
        )

    def test_explicit_department_elective_ii_untouched(self):
        r = CurriculumRow(
            sheet="EP",
            code="EGCO9999",
            title="Explicit II",
            course_type_name="Department Elective II",
            study_level="Bachelor",
            semester="Semester 1",
            credit_hours=3,
            prerequisite_code="",
            corequisite_code="",
        )
        self.assertEqual(
            effective_workbook_course_type_name(r, level_bucket="Bachelor", sem_key="SEM1"),
            "Department Elective II",
        )

    def test_dsy_university_language_codes_become_university_elective(self):
        r = CurriculumRow(
            sheet="DFY",
            code="UNCS2215",
            title="Study Skills",
            course_type_name="University",
            study_level="Diploma Second Year",
            semester="Semester 1",
            credit_hours=2,
            prerequisite_code="",
            corequisite_code="",
        )
        self.assertEqual(
            effective_workbook_course_type_name(r, level_bucket="Diploma Second Year", sem_key="SEM1"),
            "University Elective",
        )


class NormalizeSemesterTests(SimpleTestCase):
    def test_legacy_term_labels(self):
        self.assertEqual(normalize_semester_in_level("Fall"), "SEM1")
        self.assertEqual(normalize_semester_in_level("Spring"), "SEM2")
