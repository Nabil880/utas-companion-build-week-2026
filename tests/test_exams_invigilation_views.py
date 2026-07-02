from __future__ import annotations

from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.exams_invigilation.models import ExamDuty, ExamSession, InvigilationAssignment, InvigilationCycle
from apps.exams_invigilation.services import query_services
from tests.test_exams_invigilation_permissions import SHARED_BRANCH, SHARED_UNIT, _create_ac_head_user, _create_staff_user

User = get_user_model()


class InvigilationViewsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ac_head = _create_ac_head_user("invig_views_head")
        cls.invigilator = _create_staff_user("invig_views_staff", "View Invigilator")
        cls.other_staff = _create_staff_user("invig_views_other", "Other Staff")
        cls.invigilator_profile = StaffProfile.objects.get(user=cls.invigilator)
        cls.cycle = InvigilationCycle.objects.create(
            title="Published View Cycle",
            academic_year="2025/2026",
            semester="Semester 2",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=cls.ac_head,
            status=InvigilationCycle.STATUS_PUBLISHED,
        )
        session = ExamSession.objects.create(
            cycle=cls.cycle,
            exam_day="Tuesday",
            exam_date=date(2026, 6, 16),
            start_time=time(10, 30),
            sort_key="2026-06-16T10:30",
        )
        duty = ExamDuty.objects.create(
            cycle=cls.cycle,
            session=session,
            course_code="EGCO3200",
            course_title="Sample Course",
            room_number="C101",
            exam_index="3",
            source_row_index=0,
        )
        InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw="View Invigilator",
            staff_profile=cls.invigilator_profile,
            match_status=InvigilationAssignment.MATCH_MATCHED,
            status=InvigilationAssignment.STATUS_ACTIVE,
        )
        InvigilationAssignment.objects.create(
            cycle=cls.cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_2,
            staff_name_raw="Other Staff",
            staff_profile=StaffProfile.objects.get(user=cls.other_staff),
            match_status=InvigilationAssignment.MATCH_MATCHED,
            status=InvigilationAssignment.STATUS_ACTIVE,
        )

    def test_my_invigilation_duties_shows_only_logged_in_staff_assignments(self):
        assignments = list(query_services.my_invigilation_assignments(self.invigilator, cycle=self.cycle))
        self.assertEqual(len(assignments), 1)
        self.assertEqual(assignments[0].staff_profile_id, self.invigilator_profile.pk)

        client = Client()
        client.force_login(self.invigilator)
        resp = client.get(reverse("exams_invigilation:my_duties"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "My Invigilation Duties")
        self.assertContains(resp, "EGCO3200")
        self.assertNotContains(resp, "Other Staff")

    def test_published_views_load_for_staff(self):
        client = Client()
        client.force_login(self.invigilator)
        for url_name in (
            "exams_invigilation:duties_by_datetime",
            "exams_invigilation:duties_by_staff",
            "exams_invigilation:duties_by_course",
        ):
            resp = client.get(reverse(url_name, kwargs={"pk": self.cycle.pk}))
            self.assertEqual(resp.status_code, 200, url_name)
            self.assertContains(resp, "EGCO3200")

    def test_unpublished_cycle_duty_views_are_forbidden(self):
        draft_cycle = InvigilationCycle.objects.create(
            title="Draft Cycle",
            academic_year="2025/2026",
            semester="Semester 1",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_MIDTERM,
            created_by=self.ac_head,
            status=InvigilationCycle.STATUS_DRAFT,
        )
        client = Client()
        client.force_login(self.invigilator)
        resp = client.get(reverse("exams_invigilation:duties_by_datetime", kwargs={"pk": draft_cycle.pk}))
        self.assertEqual(resp.status_code, 403)

    def test_extraction_review_includes_chart_suggestions_context(self):
        from apps.exams_invigilation.models import PdfExtractionRun

        PdfExtractionRun.objects.create(
            cycle=self.cycle,
            run_number=1,
            status=PdfExtractionRun.STATUS_COMPLETED,
            blocking_issue_count=2,
            reconciliation_summary_json={
                "chart_suggestions_count": 3,
                "chart_suggestions": [
                    {
                        "source_row_index": 1,
                        "exam_index": "E53",
                        "course_code": "EGEC4160",
                        "issue_resolved": "MISSING_INVIGILATOR",
                        "current_invigilators": [],
                        "chart_candidates": [{"staff_name_raw": "Dr. Example"}],
                    }
                ],
            },
        )
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:extraction_review", kwargs={"pk": self.cycle.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Chart-informed suggestions")
        self.assertContains(resp, "Dr. Example")
        self.assertContains(resp, "E53")

        draft_cycle = InvigilationCycle.objects.create(
            title="Draft Query Cycle",
            academic_year="2024/2025",
            semester="Semester 1",
            unit=SHARED_UNIT,
            branch=SHARED_BRANCH,
            exam_type=InvigilationCycle.EXAM_TYPE_FINAL,
            created_by=self.ac_head,
            status=InvigilationCycle.STATUS_PUBLISHED,
        )
        session = ExamSession.objects.create(
            cycle=draft_cycle,
            exam_date=date(2026, 1, 1),
            start_time=time(8, 0),
            sort_key="2026-01-01T08:00",
        )
        duty = ExamDuty.objects.create(
            cycle=draft_cycle,
            session=session,
            course_code="DRAFT01",
            exam_index="9",
            source_row_index=0,
        )
        InvigilationAssignment.objects.create(
            cycle=draft_cycle,
            exam_duty=duty,
            role=InvigilationAssignment.ROLE_INVIGILATOR_1,
            staff_name_raw="Draft Only",
            status=InvigilationAssignment.STATUS_DRAFT,
        )
        groups = query_services.duties_grouped_by_course(draft_cycle)
        self.assertEqual(groups, [])
