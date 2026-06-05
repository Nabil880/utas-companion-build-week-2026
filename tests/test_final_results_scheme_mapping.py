"""
Assessment scheme mapping: verify all 9 course types bind exactly per spec.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.catalog.models import Course
from apps.final_results.models import FinalResultsOffering
from apps.final_results.services import ensure_assessment_scheme
from apps.workflows.models import WorkflowInstance

User = get_user_model()


OVERALL = {
    1: {"test1": 10, "mid": 20, "test2": 0, "lab_total": 30, "final_exam": 40},
    2: {"test1": 10, "mid": 0, "test2": 0, "lab_total": 70, "final_exam": 20},
    3: {"test1": 0, "mid": 0, "test2": 0, "lab_total": 100, "final_exam": 0},
    4: {"test1": 15, "mid": 20, "test2": 15, "lab_total": 0, "final_exam": 50},
    5: {"test1": 5, "mid": 0, "test2": 0, "lab_total": 75, "final_exam": 20},
    6: {"test1": 15, "mid": 20, "test2": 0, "lab_total": 25, "final_exam": 40},
    7: {"test1": 10, "mid": 0, "test2": 0, "lab_total": 50, "final_exam": 40},
    8: {"test1": 10, "mid": 0, "test2": 10, "lab_total": 80, "final_exam": 0},
    9: {"test1": 10, "mid": 0, "test2": 10, "lab_total": 60, "final_exam": 20},
}

LAB = {
    1: {"lab_total": 30, "lab_activity": 20, "lab_mid_assessment": 0, "lab_final_assessment": 10},
    2: {"lab_total": 70, "lab_activity": 50, "lab_mid_assessment": 10, "lab_final_assessment": 10},
    3: {"lab_total": 100, "lab_activity": 80, "lab_mid_assessment": 10, "lab_final_assessment": 10},
    4: {"lab_total": 0, "lab_activity": 0, "lab_mid_assessment": 0, "lab_final_assessment": 0},
    5: {"lab_total": 75, "lab_activity": 55, "lab_mid_assessment": 10, "lab_final_assessment": 10},
    6: {"lab_total": 25, "lab_activity": 20, "lab_mid_assessment": 0, "lab_final_assessment": 5},
    7: {"lab_total": 50, "lab_activity": 50, "lab_mid_assessment": 0, "lab_final_assessment": 0},
    8: {"lab_total": 80, "lab_activity": 40, "lab_mid_assessment": 20, "lab_final_assessment": 20},
    9: {"lab_total": 60, "lab_activity": 20, "lab_mid_assessment": 20, "lab_final_assessment": 20},
}


class FinalResultsSchemeMappingTests(TestCase):
    def _offering_for_type(self, type_no: int) -> FinalResultsOffering:
        u = User.objects.create_user(username=f"u{type_no}", password="pass12345")
        course = Course.objects.create(
            code=f"EGCO{1000+type_no}",
            title=f"C{type_no}",
            course_type=type_no,
            hours_theory=2,
            hours_practical=2,
        )
        wf = WorkflowInstance.objects.create(workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=u)
        return FinalResultsOffering.objects.create(course=course, semester="1", academic_year="2025-26", workflow=wf, created_by=u)

    def test_all_9_course_types_bind_correct_weights(self):
        for t in range(1, 10):
            with self.subTest(course_type=t):
                offering = self._offering_for_type(t)
                scheme = ensure_assessment_scheme(offering)

                self.assertEqual(scheme["course_type"]["type_no"], t)
                self.assertEqual(scheme["overall_total_weight"], 100)

                theory = scheme["components"]["theory"]["items"]
                self.assertEqual(theory["test1"]["weight"], OVERALL[t]["test1"])
                self.assertEqual(theory["mid"]["weight"], OVERALL[t]["mid"])
                self.assertEqual(theory["test2"]["weight"], OVERALL[t]["test2"])
                self.assertEqual(theory["final_exam"]["weight"], OVERALL[t]["final_exam"])
                self.assertEqual(theory["test1"]["enabled"], OVERALL[t]["test1"] > 0)
                self.assertEqual(theory["mid"]["enabled"], OVERALL[t]["mid"] > 0)
                self.assertEqual(theory["test2"]["enabled"], OVERALL[t]["test2"] > 0)
                self.assertEqual(theory["final_exam"]["enabled"], OVERALL[t]["final_exam"] > 0)

                lab = scheme["components"]["lab"]["items"]
                self.assertEqual(lab["lab_total"]["weight"], OVERALL[t]["lab_total"])
                self.assertEqual(scheme["lab_enabled"], OVERALL[t]["lab_total"] > 0)

                self.assertEqual(lab["lab_activity"]["weight"], LAB[t]["lab_activity"])
                self.assertEqual(lab["lab_mid_assessment"]["weight"], LAB[t]["lab_mid_assessment"])
                self.assertEqual(lab["lab_final_assessment"]["weight"], LAB[t]["lab_final_assessment"])

                self.assertEqual(lab["lab_activity"]["enabled"], LAB[t]["lab_activity"] > 0 and OVERALL[t]["lab_total"] > 0)
                self.assertEqual(lab["lab_mid_assessment"]["enabled"], LAB[t]["lab_mid_assessment"] > 0 and OVERALL[t]["lab_total"] > 0)
                self.assertEqual(lab["lab_final_assessment"]["enabled"], LAB[t]["lab_final_assessment"] > 0 and OVERALL[t]["lab_total"] > 0)

                offering.refresh_from_db()
                self.assertEqual(offering.assessment_scheme_json["course_type"]["type_no"], t)

