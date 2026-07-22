"""
Final Results lab marks entry UI: renders active lab subcomponents and saves values.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import StaffProfile
from apps.catalog.models import Course
from apps.final_results.models import (
    FinalResultsLabActivityMark,
    FinalResultsLabEntryRequest,
    FinalResultsLabMark,
    FinalResultsOffering,
    FinalResultsRosterEntry,
)
from apps.final_results.services import ensure_assessment_scheme, ensure_blank_mark_records_for_offering
from apps.workflows.models import AuditLog, Task, WorkflowInstance

User = get_user_model()


class FinalResultsLabEntryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="luser", password="pass12345")
        self.assignee = User.objects.create_user(username="labhandler", password="pass12345")
        StaffProfile.objects.create(
            user=self.assignee,
            name="Lab Handler",
            email="labhandler@example.com",
            designation="Lecturer",
            specialization="Computer Engineering",
        )

    def _offering(self, *, course_type: int) -> FinalResultsOffering:
        course = Course.objects.create(code=f"EGCO{3000+course_type}", title="C", course_type=course_type)
        wf = WorkflowInstance.objects.create(workflow_type="FINAL_RESULTS", status="IN_PROGRESS", context={}, created_by=self.user)
        offering = FinalResultsOffering.objects.create(course=course, semester="1", academic_year="2025-26", workflow=wf, created_by=self.user)
        FinalResultsRosterEntry.objects.create(offering=offering, student_number="99S92001", student_name="A", section_number="1")
        FinalResultsRosterEntry.objects.create(offering=offering, student_number="99J92002", student_name="B", section_number="1")
        ensure_assessment_scheme(offering)
        ensure_blank_mark_records_for_offering(offering)
        return offering

    def test_lab_disabled_type4_shows_message(self):
        offering = self._offering(course_type=4)
        self.client.login(username="luser", password="pass12345")
        r = self.client.get(reverse("final_results_lab_entry", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Lab is disabled", html=False)

    def test_renders_correct_components_type1(self):
        # Type 1: Activity enabled, Mid disabled, Final enabled
        offering = self._offering(course_type=1)
        self.client.login(username="luser", password="pass12345")
        r = self.client.get(reverse("final_results_lab_entry", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Act 1")
        self.assertContains(r, "Final assessment")
        self.assertNotContains(r, "Lab Mid")
        self.assertContains(r, "Lab activity columns")

    def test_renders_correct_components_type2(self):
        # Type 2: Activity + Mid + Final all enabled
        offering = self._offering(course_type=2)
        self.client.login(username="luser", password="pass12345")
        r = self.client.get(reverse("final_results_lab_entry", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Act 1")
        self.assertContains(r, "Lab Mid")
        self.assertContains(r, "Final assessment")
        self.assertContains(r, "final-results-mark--attention")

    def test_save_activity_and_mid_final(self):
        offering = self._offering(course_type=2)
        self.client.login(username="luser", password="pass12345")
        r0 = offering.roster_entries.order_by("id").first()
        post = {
            f"act_{r0.id}_1": "5",
            f"act_{r0.id}_2": "7.5",
            f"lab_mid_assessment_mark_{r0.id}": "9",
            f"lab_final_assessment_mark_{r0.id}": "10",
        }
        resp = self.client.post(reverse("final_results_lab_entry", kwargs={"pk": offering.pk}), post)
        self.assertEqual(resp.status_code, 302)
        lm = FinalResultsLabMark.objects.get(roster_entry=r0)
        self.assertEqual(str(lm.lab_mid_assessment_mark), "9.00")
        self.assertEqual(str(lm.lab_final_assessment_mark), "10.00")
        a1 = FinalResultsLabActivityMark.objects.get(lab_mark=lm, activity_no=1)
        a2 = FinalResultsLabActivityMark.objects.get(lab_mark=lm, activity_no=2)
        self.assertEqual(str(a1.mark), "5.00")
        self.assertEqual(str(a2.mark), "7.50")

    def test_invalid_negative_rejected(self):
        offering = self._offering(course_type=2)
        self.client.login(username="luser", password="pass12345")
        r0 = offering.roster_entries.order_by("id").first()
        post = {f"act_{r0.id}_1": "-1"}
        resp = self.client.post(reverse("final_results_lab_entry", kwargs={"pk": offering.pk}), post)
        self.assertEqual(resp.status_code, 200)
        lm = FinalResultsLabMark.objects.get(roster_entry=r0)
        a1 = FinalResultsLabActivityMark.objects.get(lab_mark=lm, activity_no=1)
        self.assertIsNone(a1.mark)

    def test_save_can_increase_activity_slot_count_and_persist_new_column(self):
        offering = self._offering(course_type=2)
        self.client.login(username="luser", password="pass12345")
        r0 = offering.roster_entries.order_by("id").first()
        post = {
            "activity_count": "12",
            f"act_{r0.id}_12": "6",
        }
        resp = self.client.post(reverse("final_results_lab_entry", kwargs={"pk": offering.pk}), post)
        self.assertEqual(resp.status_code, 302)
        offering.refresh_from_db()
        self.assertEqual(
            offering.assessment_scheme_json["components"]["lab"]["items"]["lab_activity"]["activity_count"],
            12,
        )
        lm = FinalResultsLabMark.objects.get(roster_entry=r0)
        self.assertTrue(FinalResultsLabActivityMark.objects.filter(lab_mark=lm, activity_no=12).exists())
        self.assertEqual(str(FinalResultsLabActivityMark.objects.get(lab_mark=lm, activity_no=12).mark), "6.00")

    def test_offering_card_reflects_saved_activity_slot_count(self):
        offering = self._offering(course_type=2)
        scheme = offering.assessment_scheme_json
        scheme["components"]["lab"]["items"]["lab_activity"]["activity_count"] = 14
        offering.assessment_scheme_json = scheme
        offering.save(update_fields=["assessment_scheme_json"])

        self.client.login(username="luser", password="pass12345")
        response = self.client.get(reverse("final_results_offering_detail", kwargs={"pk": offering.pk}))
        self.assertContains(response, "14 slots")

    def test_unsaved_changes_warning_script_present(self):
        offering = self._offering(course_type=2)
        self.client.login(username="luser", password="pass12345")
        response = self.client.get(reverse("final_results_lab_entry", kwargs={"pk": offering.pk}))
        self.assertContains(response, "beforeunload")
        self.assertContains(response, "id_activity_count")

    def test_owner_can_send_lab_entry_request_to_staff(self):
        offering = self._offering(course_type=2)
        self.client.login(username="luser", password="pass12345")

        response = self.client.post(
            reverse("final_results_lab_entry_request_create", kwargs={"pk": offering.pk}),
            {"assignee_id": str(self.assignee.id)},
        )

        self.assertEqual(response.status_code, 302)
        task = Task.objects.get(task_type="FINAL_RESULTS_LAB_ENTRY")
        req = FinalResultsLabEntryRequest.objects.get(task=task)
        self.assertEqual(task.assigned_to, self.assignee)
        self.assertEqual(req.status, FinalResultsLabEntryRequest.STATUS_SENT)
        self.assertTrue(
            AuditLog.objects.filter(action="FINAL_RESULTS_LAB_ENTRY_SENT", entity_id=str(req.id)).exists()
        )

    def test_task_detail_redirects_assignee_to_lab_entry_page(self):
        offering = self._offering(course_type=2)
        self.client.login(username="luser", password="pass12345")
        self.client.post(
            reverse("final_results_lab_entry_request_create", kwargs={"pk": offering.pk}),
            {"assignee_id": str(self.assignee.id)},
        )
        task = Task.objects.get(task_type="FINAL_RESULTS_LAB_ENTRY")

        self.client.logout()
        self.client.login(username="labhandler", password="pass12345")
        response = self.client.get(reverse("task_detail", kwargs={"task_id": task.id}))

        self.assertRedirects(response, reverse("final_results_lab_entry_task", kwargs={"task_id": task.id}))

    def test_dashboard_links_final_results_lab_task_directly_to_lab_page(self):
        offering = self._offering(course_type=2)
        self.client.login(username="luser", password="pass12345")
        self.client.post(
            reverse("final_results_lab_entry_request_create", kwargs={"pk": offering.pk}),
            {"assignee_id": str(self.assignee.id)},
        )
        task = Task.objects.get(task_type="FINAL_RESULTS_LAB_ENTRY")

        self.client.logout()
        self.client.login(username="labhandler", password="pass12345")
        response = self.client.get(reverse("dashboard_home"))

        self.assertContains(response, reverse("final_results_lab_entry_task", kwargs={"task_id": task.id}))

    def test_assignee_can_submit_lab_entries_back_to_requester(self):
        offering = self._offering(course_type=2)
        roster_entry = offering.roster_entries.order_by("id").first()
        self.client.login(username="luser", password="pass12345")
        self.client.post(
            reverse("final_results_lab_entry_request_create", kwargs={"pk": offering.pk}),
            {"assignee_id": str(self.assignee.id)},
        )
        task = Task.objects.get(task_type="FINAL_RESULTS_LAB_ENTRY")

        self.client.logout()
        self.client.login(username="labhandler", password="pass12345")
        response = self.client.post(
            reverse("final_results_lab_entry_task", kwargs={"task_id": task.id}),
            {
                "submit_lab_entries": "1",
                f"act_{roster_entry.id}_1": "6.5",
                f"lab_final_assessment_mark_{roster_entry.id}": "8",
            },
        )

        self.assertRedirects(response, reverse("dashboard_home"))
        task.refresh_from_db()
        req = task.final_results_lab_entry_request
        req.refresh_from_db()
        lab_mark = FinalResultsLabMark.objects.get(roster_entry=roster_entry)
        self.assertEqual(task.status, "DONE")
        self.assertEqual(req.status, FinalResultsLabEntryRequest.STATUS_RETURNED)
        self.assertEqual(str(lab_mark.lab_final_assessment_mark), "8.00")
        self.assertEqual(str(FinalResultsLabActivityMark.objects.get(lab_mark=lab_mark, activity_no=1).mark), "6.50")
        self.assertTrue(
            AuditLog.objects.filter(action="FINAL_RESULTS_LAB_ENTRY_RETURNED", entity_id=str(req.id)).exists()
        )

    def test_activity_above_component_max_rejected(self):
        # Type 1: activity component weight is 20; an activity of 21 must be rejected.
        offering = self._offering(course_type=1)
        self.client.login(username="luser", password="pass12345")
        r0 = offering.roster_entries.order_by("id").first()
        post = {f"act_{r0.id}_1": "21"}
        resp = self.client.post(reverse("final_results_lab_entry", kwargs={"pk": offering.pk}), post)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Activity 1 must be between 0 and 20.")
        lm = FinalResultsLabMark.objects.get(roster_entry=r0)
        a1 = FinalResultsLabActivityMark.objects.get(lab_mark=lm, activity_no=1)
        self.assertIsNone(a1.mark)

    def test_lab_final_assessment_above_max_rejected(self):
        # Type 1: lab final assessment weight is 10; a value of 11 must be rejected.
        offering = self._offering(course_type=1)
        self.client.login(username="luser", password="pass12345")
        r0 = offering.roster_entries.order_by("id").first()
        post = {f"lab_final_assessment_mark_{r0.id}": "11"}
        resp = self.client.post(reverse("final_results_lab_entry", kwargs={"pk": offering.pk}), post)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Lab final assessment must be between 0 and 10.")
        lm = FinalResultsLabMark.objects.get(roster_entry=r0)
        self.assertIsNone(lm.lab_final_assessment_mark)

    def test_computed_lab_total_cannot_exceed_lab_total_weight(self):
        # Misconfigured scheme: shrink lab_total weight; in-range components must still be
        # blocked when their computed total exceeds the configured lab total.
        offering = self._offering(course_type=2)
        scheme = offering.assessment_scheme_json
        scheme["components"]["lab"]["items"]["lab_total"]["weight"] = 5
        offering.assessment_scheme_json = scheme
        offering.save(update_fields=["assessment_scheme_json"])

        self.client.login(username="luser", password="pass12345")
        r0 = offering.roster_entries.order_by("id").first()
        post = {
            f"act_{r0.id}_1": "50",
            f"lab_final_assessment_mark_{r0.id}": "10",
        }
        resp = self.client.post(reverse("final_results_lab_entry", kwargs={"pk": offering.pk}), post)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Lab total cannot exceed 5.")
        lm = FinalResultsLabMark.objects.get(roster_entry=r0)
        a1 = FinalResultsLabActivityMark.objects.get(lab_mark=lm, activity_no=1)
        self.assertIsNone(a1.mark)

    def test_lab_entry_page_shows_thresholds(self):
        # Type 1: activity 20, final 10, lab total 30; temp assumption text removed.
        offering = self._offering(course_type=1)
        self.client.login(username="luser", password="pass12345")
        r = self.client.get(reverse("final_results_lab_entry", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Out of 20")
        self.assertContains(r, "Out of 10")
        self.assertContains(r, "Lab total: 30%")

    def test_anonymous_blocked(self):
        offering = self._offering(course_type=1)
        r = self.client.get(reverse("final_results_lab_entry", kwargs={"pk": offering.pk}))
        self.assertEqual(r.status_code, 302)
