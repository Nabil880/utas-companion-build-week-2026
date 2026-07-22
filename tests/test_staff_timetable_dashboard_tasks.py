"""COURSE-WORKSPACE-H2B-C-D: Staff Timetable review tasks on Dashboard My Tasks."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import AcademicTermSequence
from apps.course_workspace.models import StaffSemesterTimetable
from apps.course_workspace.timetable_constants import (
    STATUS_APPROVED,
    STATUS_ARCHIVED,
    STATUS_DRAFT,
    STATUS_RETURNED,
    STATUS_SUBMITTED,
)
from apps.course_workspace.timetable_dashboard import (
    staff_timetable_review_dashboard_items,
)
from apps.dashboard.views import _merge_dashboard_my_tasks
from apps.workflows.models import Task, WorkflowInstance

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
OTHER_UNIT = "Mechanical & Industrial Engineering"
SPEC = "Computer Engineering"
DEPT = "Engineering & Technology"


class StaffTimetableDashboardTasksTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        today = timezone.localdate()
        cls.term, _ = AcademicTermSequence.objects.get_or_create(
            year=2026,
            term_code=AcademicTermSequence.TERM_SPRING,
            defaults={
                "term_label": "2026 Spring",
                "semester_number": 69,
                "sort_order": 69,
                "is_active": True,
            },
        )
        AcademicTermSequence.objects.exclude(pk=cls.term.pk).update(
            start_date=None, end_date=None
        )
        cls.term.start_date = today - timedelta(days=14)
        cls.term.end_date = today + timedelta(days=60)
        cls.term.is_active = True
        cls.term.save(update_fields=["start_date", "end_date", "is_active"])

        cls.submitter = User.objects.create_user(
            username="h2bcd_yusuf",
            email="yusuf.h2bcd@example.com",
            password="pass",
        )
        cls.reviewer = User.objects.create_user(
            username="ahlam.alshukaili",
            email="ahlam.h2bcd@example.com",
            password="pass",
        )
        cls.unrelated_pc = User.objects.create_user(
            username="h2bcd_other_pc",
            email="other.pc.h2bcd@example.com",
            password="pass",
        )
        cls.cross_branch_pc = User.objects.create_user(
            username="h2bcd_shinas_pc",
            email="shinas.pc.h2bcd@example.com",
            password="pass",
        )

        cls.submitter_sp = StaffProfile.objects.create(
            user=cls.submitter,
            name="Yusuf Al Test",
            email=cls.submitter.email,
            role=cls.role_lecturer,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        cls.reviewer_sp = StaffProfile.objects.create(
            user=cls.reviewer,
            name="Dr. Ahlam Ibrahim Said Al Shukaili",
            email=cls.reviewer.email,
            role=cls.role_pc,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.unrelated_pc,
            name="Unrelated PC",
            email=cls.unrelated_pc.email,
            role=cls.role_pc,
            unit=OTHER_UNIT,
            specialization="Mechanical Engineering",
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )
        StaffProfile.objects.create(
            user=cls.cross_branch_pc,
            name="Shinas PC",
            email=cls.cross_branch_pc.email,
            role=cls.role_pc,
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.SHINAS,
        )

    def _make_submitted_timetable(self, **overrides):
        defaults = {
            "staff_profile": self.submitter_sp,
            "term": self.term,
            "branch": UtasBranch.MUSCAT,
            "unit": UNIT,
            "specialization": SPEC,
            "status": STATUS_SUBMITTED,
            "submitted_to": self.reviewer,
            "submitted_at": timezone.now(),
            "created_by": self.submitter,
        }
        defaults.update(overrides)
        return StaffSemesterTimetable.objects.create(**defaults)

    def _my_tasks_html(self, user):
        client = Client()
        client.force_login(user)
        resp = client.get(reverse("dashboard_home"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        if "My Tasks" not in body:
            return body
        return body.split("My Tasks", 1)[1].split("Tasks I Issued", 1)[0]

    def test_submitted_appears_in_reviewer_my_tasks(self):
        tt = self._make_submitted_timetable()
        html = self._my_tasks_html(self.reviewer)
        self.assertIn("Review staff timetable", html)
        self.assertIn(
            "Review the submitted staff timetable for approval.", html
        )
        self.assertIn("Yusuf Al Test", html)
        self.assertIn("Staff Timetable", html)
        self.assertIn("Electrical, Electronics &amp; Computer Engineering", html)
        self.assertIn("Muscat", html)
        self.assertIn(self.term.term_label, html)
        detail_url = reverse(
            "course_workspace:staff_timetable_review_detail", kwargs={"pk": tt.pk}
        )
        self.assertIn(detail_url, html)

    def test_task_uses_submitter_staff_profile_name(self):
        self._make_submitted_timetable()
        items = staff_timetable_review_dashboard_items(self.reviewer)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0][1]["submitter_name"], "Yusuf Al Test")

    def test_unrelated_pc_does_not_see_task(self):
        self._make_submitted_timetable()
        html = self._my_tasks_html(self.unrelated_pc)
        self.assertNotIn("Review staff timetable", html)
        self.assertEqual(staff_timetable_review_dashboard_items(self.unrelated_pc), [])

    def test_cross_branch_pc_does_not_see_task(self):
        self._make_submitted_timetable()
        html = self._my_tasks_html(self.cross_branch_pc)
        self.assertNotIn("Review staff timetable", html)
        self.assertEqual(
            staff_timetable_review_dashboard_items(self.cross_branch_pc), []
        )

    def test_submitter_does_not_see_review_task_unless_assignee(self):
        self._make_submitted_timetable()
        html = self._my_tasks_html(self.submitter)
        self.assertNotIn("Review staff timetable", html)
        self.assertEqual(staff_timetable_review_dashboard_items(self.submitter), [])

    def test_returned_no_longer_in_my_tasks(self):
        tt = self._make_submitted_timetable()
        tt.status = STATUS_RETURNED
        tt.save(update_fields=["status", "updated_at"])
        self.assertEqual(staff_timetable_review_dashboard_items(self.reviewer), [])
        html = self._my_tasks_html(self.reviewer)
        self.assertNotIn("Review staff timetable", html)

    def test_approved_no_longer_in_my_tasks(self):
        tt = self._make_submitted_timetable()
        tt.status = STATUS_APPROVED
        tt.save(update_fields=["status", "updated_at"])
        self.assertEqual(staff_timetable_review_dashboard_items(self.reviewer), [])

    def test_archived_does_not_appear(self):
        tt = self._make_submitted_timetable()
        tt.status = STATUS_ARCHIVED
        tt.archived_at = timezone.now()
        tt.save(update_fields=["status", "archived_at", "updated_at"])
        self.assertEqual(staff_timetable_review_dashboard_items(self.reviewer), [])

    def test_draft_does_not_appear(self):
        self._make_submitted_timetable(
            status=STATUS_DRAFT, submitted_to=None, submitted_at=None
        )
        self.assertEqual(staff_timetable_review_dashboard_items(self.reviewer), [])

    def test_no_duplicate_task_for_one_timetable(self):
        self._make_submitted_timetable()
        items = [
            i
            for i in _merge_dashboard_my_tasks(self.reviewer)
            if i.get("type") == "staff_timetable_review"
        ]
        self.assertEqual(len(items), 1)
        html = self._my_tasks_html(self.reviewer)
        self.assertEqual(html.count("Review staff timetable"), 1)

    def test_existing_ejada_style_workflow_tasks_still_render(self):
        self._make_submitted_timetable()
        wf = WorkflowInstance.objects.create(
            workflow_type="EJADA",
            status="IN_PROGRESS",
            context={"unit": UNIT, "branch": "Muscat", "semester": "Spring"},
            created_by=self.reviewer,
        )
        Task.objects.create(
            workflow=wf,
            task_type="EJADA_STAFF_CONFIRM",
            title="Confirm Ejada objectives",
            status="TODO",
            assigned_to=self.reviewer,
            payload={"description": "Confirm your objectives.", "staff_plan_id": 1},
        )
        html = self._my_tasks_html(self.reviewer)
        self.assertIn("Review staff timetable", html)
        self.assertIn("Confirm Ejada objectives", html)

    def test_tasks_i_issued_deferred_no_timetable_card(self):
        """Tasks I Issued remains WorkflowInstance-only; timetable deferred."""
        self._make_submitted_timetable()
        client = Client()
        client.force_login(self.submitter)
        resp = client.get(reverse("dashboard_home"))
        body = resp.content.decode()
        if "Tasks I Issued" in body:
            issued = body.split("Tasks I Issued", 1)[1]
            self.assertNotIn("Review staff timetable", issued)
            self.assertNotIn(f"Staff Timetable · {UNIT}", issued)
