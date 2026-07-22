"""
Final Results theory marks entry UI: renders active components and saves values.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.catalog.models import Course
from apps.final_results.models import FinalResultsOffering, FinalResultsRosterEntry, FinalResultsTheoryMark
from apps.final_results.services import ensure_assessment_scheme, ensure_blank_mark_records_for_offering
from apps.workflows.models import WorkflowInstance

User = get_user_model()


class FinalResultsTheoryEntryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="tuser", password="pass12345")

    def _offering(self, *, course_type: int) -> FinalResultsOffering:
        course = Course.objects.create(code=f"EGCO{2000+course_type}", title="C", course_type=course_type)
        wf = WorkflowInstance.objects.create(workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=self.user)
        offering = FinalResultsOffering.objects.create(course=course, semester="1", academic_year="2025-26", workflow=wf, created_by=self.user)
        # Add roster entries
        FinalResultsRosterEntry.objects.create(offering=offering, student_number="99S92001", student_name="A", section_number="1")
        FinalResultsRosterEntry.objects.create(offering=offering, student_number="99J92002", student_name="B", section_number="1")
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        return offering

    def test_renders_only_active_components_type2(self):
        # Type 2 overall: test1=10, mid=0, test2=0, final=20
        offering = self._offering(course_type=2)
        self.client.login(username="tuser", password="pass12345")
        r = self.client.get(reverse("final_results_theory_entry", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Test 1/Assignment")
        self.assertContains(r, "Final Exam")
        self.assertNotContains(r, "Mid")
        self.assertNotContains(r, "Test 2/Assignment")
        self.assertContains(r, "final-results-mark--attention")
        self.assertContains(r, "Theory total")
        self.assertContains(r, "Type 2")

    def test_save_marks_persists(self):
        offering = self._offering(course_type=2)
        self.client.login(username="tuser", password="pass12345")
        roster = list(offering.roster_entries.order_by("id"))
        r0 = roster[0]
        post = {
            f"test1_mark_{r0.id}": "8",
            f"final_exam_mark_{r0.id}": "20",
        }
        resp = self.client.post(reverse("final_results_theory_entry", kwargs={"pk": offering.pk}), post)
        self.assertEqual(resp.status_code, 302)
        tm = FinalResultsTheoryMark.objects.get(roster_entry=r0)
        self.assertEqual(str(tm.test1_mark), "8.00")
        self.assertEqual(str(tm.final_exam_mark), "20.00")

    def test_invalid_values_rejected(self):
        offering = self._offering(course_type=2)
        self.client.login(username="tuser", password="pass12345")
        r0 = offering.roster_entries.first()
        # test1 max is 10 -> 11 invalid; final max is 20 -> -1 invalid
        post = {
            f"test1_mark_{r0.id}": "11",
            f"final_exam_mark_{r0.id}": "-1",
        }
        resp = self.client.post(reverse("final_results_theory_entry", kwargs={"pk": offering.pk}), post)
        self.assertEqual(resp.status_code, 200)
        tm = FinalResultsTheoryMark.objects.get(roster_entry=r0)
        self.assertIsNone(tm.test1_mark)
        self.assertIsNone(tm.final_exam_mark)

    def test_anonymous_blocked(self):
        offering = self._offering(course_type=4)
        r = self.client.get(reverse("final_results_theory_entry", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 302)

    def test_status_and_remarks_save(self):
        offering = self._offering(course_type=2)
        self.client.login(username="tuser", password="pass12345")
        roster = list(offering.roster_entries.order_by("id"))
        r0, r1 = roster[0], roster[1]
        response = self.client.post(
            reverse("final_results_theory_entry", kwargs={"pk": offering.pk}),
            {
                f"exam_status_{r0.id}": FinalResultsTheoryMark.EXAM_STATUS_WITHDRAWN,
                f"status_remarks_{r0.id}": "Left mid-semester",
                f"exam_status_{r1.id}": FinalResultsTheoryMark.EXAM_STATUS_ABSENT,
                f"status_remarks_{r1.id}": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        tm0 = FinalResultsTheoryMark.objects.get(roster_entry=r0)
        tm1 = FinalResultsTheoryMark.objects.get(roster_entry=r1)
        self.assertEqual(tm0.exam_status, FinalResultsTheoryMark.EXAM_STATUS_WITHDRAWN)
        self.assertEqual(tm0.status_remarks, "Left mid-semester")
        self.assertEqual(tm1.exam_status, FinalResultsTheoryMark.EXAM_STATUS_ABSENT)

    def test_status_choices_render_on_page(self):
        offering = self._offering(course_type=2)
        self.client.login(username="tuser", password="pass12345")
        response = self.client.get(reverse("final_results_theory_entry", kwargs={"pk": offering.pk}))
        self.assertContains(response, "Status")
        self.assertContains(response, "Remarks")
        self.assertContains(response, "Took exam")
        self.assertContains(response, "Cheating case")

    def test_status_and_remarks_columns_after_theory_marks(self):
        offering = self._offering(course_type=2)
        self.client.login(username="tuser", password="pass12345")
        response = self.client.get(reverse("final_results_theory_entry", kwargs={"pk": offering.pk}))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        final_exam_pos = content.find("Final Exam")
        status_header_pos = content.find(">Status</th>")
        remarks_header_pos = content.find(">Remarks</th>")
        self.assertGreater(final_exam_pos, 0)
        self.assertGreater(status_header_pos, final_exam_pos)
        self.assertGreater(remarks_header_pos, status_header_pos)

    def test_existing_theory_rows_default_to_took_exam(self):
        offering = self._offering(course_type=2)
        for tm in FinalResultsTheoryMark.objects.filter(roster_entry__offering=offering):
            self.assertEqual(tm.exam_status, FinalResultsTheoryMark.EXAM_STATUS_TOOK_EXAM)
