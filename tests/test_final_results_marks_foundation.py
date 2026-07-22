"""
Final Results marks foundation: assessment scheme + blank theory/lab mark records.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.catalog.models import Course
from apps.final_results.models import (
    FinalResultsLabActivityMark,
    FinalResultsLabMark,
    FinalResultsOffering,
    FinalResultsRosterEntry,
    FinalResultsTheoryMark,
)
from apps.final_results.services import ensure_assessment_scheme, ensure_blank_mark_records_for_offering
from apps.workflows.models import WorkflowInstance

User = get_user_model()


class FinalResultsMarksFoundationTests(TestCase):
    def test_scheme_initializes_and_persists(self):
        course = Course.objects.create(code="EGCO1000", title="X", hours_theory=2, hours_practical=0, course_type=4)
        u = User.objects.create_user(username="u1", password="pass12345")
        wf = WorkflowInstance.objects.create(workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=u)
        offering = FinalResultsOffering.objects.create(course=course, semester="1", academic_year="2025-26", workflow=wf, created_by=u)

        scheme = ensure_assessment_scheme(offering)
        self.assertEqual(scheme.get("version"), 3)
        self.assertEqual(scheme.get("course_type", {}).get("type_no"), 4)
        self.assertEqual(bool(scheme.get("lab_enabled")), False)
        self.assertEqual(scheme.get("overall_total_weight"), 100)
        offering.refresh_from_db()
        self.assertEqual(offering.assessment_scheme_json.get("version"), 3)

    def test_blank_marks_created_for_roster(self):
        course = Course.objects.create(code="EGCO1001", title="Y", hours_theory=2, hours_practical=2, course_type=2)
        u = User.objects.create_user(username="u2", password="pass12345")
        wf = WorkflowInstance.objects.create(workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=u)
        offering = FinalResultsOffering.objects.create(course=course, semester="2", academic_year="2025-26", workflow=wf, created_by=u)

        r1 = FinalResultsRosterEntry.objects.create(offering=offering, student_number="99S92001", student_name="A", section_number="1")
        r2 = FinalResultsRosterEntry.objects.create(offering=offering, student_number="99S90001", student_name="B", section_number="1")

        t_created, l_created = ensure_blank_mark_records_for_offering(offering)
        self.assertEqual(t_created, 2)
        self.assertEqual(l_created, 2)
        self.assertTrue(FinalResultsTheoryMark.objects.filter(roster_entry=r1).exists())
        self.assertTrue(FinalResultsTheoryMark.objects.filter(roster_entry=r2).exists())
        self.assertTrue(FinalResultsLabMark.objects.filter(roster_entry=r1).exists())
        self.assertTrue(FinalResultsLabMark.objects.filter(roster_entry=r2).exists())
        lm1 = FinalResultsLabMark.objects.get(roster_entry=r1)
        lm2 = FinalResultsLabMark.objects.get(roster_entry=r2)
        # Default lab activity slots (10) are created when lab is enabled.
        self.assertEqual(FinalResultsLabActivityMark.objects.filter(lab_mark=lm1).count(), 10)
        self.assertEqual(FinalResultsLabActivityMark.objects.filter(lab_mark=lm2).count(), 10)

        # Idempotent
        t2, l2 = ensure_blank_mark_records_for_offering(offering)
        self.assertEqual(t2, 0)
        self.assertEqual(l2, 0)
        self.assertEqual(FinalResultsLabActivityMark.objects.filter(lab_mark=lm1).count(), 10)

