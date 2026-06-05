"""
Regression: pure functions in exam_moderation.services (stable business rules).
"""

from django.test import SimpleTestCase

from apps.exam_moderation.services import (
    CloInput,
    MappingRowInput,
    calculate_course_outcomes,
    calculate_lots_hots_targets,
    calculate_mapping_matrix_cognitive_summary,
)


class ExamModerationServicesTests(SimpleTestCase):
    def test_lots_hots_targets_bachelor_vs_default(self):
        lo, hi = calculate_lots_hots_targets("Bachelor of Engineering")
        self.assertEqual((lo, hi), (0.30, 0.70))
        lo_d, hi_d = calculate_lots_hots_targets("Advanced Diploma in X")
        self.assertEqual((lo_d, hi_d), (0.35, 0.65))
        lo_def, hi_def = calculate_lots_hots_targets("unknown")
        self.assertEqual((lo_def, hi_def), (0.50, 0.50))

    def test_calculate_course_outcomes_mid_distributes_marks(self):
        clos = [
            CloInput(
                clo_no="1",
                clo_text="First outcome",
                contact_hours=30.0,
                included_for="MID",
            ),
            CloInput(
                clo_no="2",
                clo_text="Second outcome",
                contact_hours=30.0,
                included_for="MID",
            ),
        ]
        results, totals = calculate_course_outcomes(
            "MID",
            mid_marks_total=20,
            final_marks_total=40,
            clos=clos,
        )
        self.assertEqual(totals.total_mid_marks_display, 20)
        self.assertEqual(results[0].mid_marks_display, 10)
        self.assertEqual(results[1].mid_marks_display, 10)

    def test_mapping_matrix_cognitive_summary_totals_and_ratios(self):
        rows = [
            MappingRowInput(
                question_type="MCQ_TF_MATCHING",
                section_label="A",
                question_no="1",
                clo_no="CLO1",
                cognitive_level="REMEMBER",
                marks=10.0,
            ),
            MappingRowInput(
                question_type="SHORT_ANSWER",
                section_label="B",
                question_no="2",
                clo_no="CLO1",
                cognitive_level="APPLY",
                marks=30.0,
            ),
        ]
        summary = calculate_mapping_matrix_cognitive_summary(rows)
        self.assertEqual(summary["totalMarks"], 40.0)
        self.assertEqual(summary["lotsMarks"], 10.0)
        self.assertEqual(summary["hotsMarks"], 30.0)
        self.assertAlmostEqual(summary["lotsRatio"], 0.25)
        self.assertAlmostEqual(summary["hotsRatio"], 0.75)
