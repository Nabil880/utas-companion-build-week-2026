"""
Phase 1 UI label regression smoke tests (CDP faculty button, Exam Moderation mapping matrix).
"""

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.models import CDPDocument
from apps.exam_moderation.models import ExamModerationCLO, ExamModerationRequest

User = get_user_model()


class Phase1CdpFacultyDetailsLabelSmokeTests(TestCase):
    """Faculty Details add control uses Phase 1 label; Prepared-by may still say Add staff."""

    def test_cdp_faculty_details_uses_add_faculty_label(self):
        owner = User.objects.create_user(
            username="cdp_label_smoke",
            email="cdp.label@example.com",
            password="pw-cdp-label",
        )
        data = default_cdp_data()
        doc = CDPDocument.objects.create(
            owner=owner,
            course_code="LBLPH1",
            course_title="Label Smoke Course",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=data,
        )
        self.client = Client(enforce_csrf_checks=False)
        self.client.login(username="cdp_label_smoke", password="pw-cdp-label")
        r = self.client.get(reverse("cdp_edit", args=[doc.id]))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('@click="addFaculty()">Add faculty', html)
        self.assertIn('@click="addPreparedByRow()">Add staff', html)


class Phase1ExamModerationMappingMatrixLabelSmokeTests(TestCase):
    """Step 2 mapping matrix add-row buttons use unified Phase 1 label."""

    def setUp(self):
        self.owner = User.objects.create_user(
            username="em_label_smoke",
            email="em.label@example.com",
            password="pw-em-label",
        )
        self.client = Client(enforce_csrf_checks=False)

    def test_exam_moderation_mapping_matrix_uses_add_question_labels(self):
        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            source_type="MANUAL",
            semester="S1",
            academic_year="2025-26",
            unit="U",
            course_code="LBLPH2",
            course_title="Mapping Label Smoke",
            nature_of_course="Theory",
            level="Bachelor",
            specialization="CE",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="DRAFT",
        )
        ExamModerationCLO.objects.create(
            request=req,
            clo_no="1",
            clo_text="CLO smoke",
            contact_hours=10.0,
            included_for="MID",
            sort_order=0,
        )
        self.client.login(username="em_label_smoke", password="pw-em-label")
        r = self.client.get(reverse("exam_moderation_edit", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertGreaterEqual(html.count("Add Question"), 3)
        self.assertNotIn("Add MCQ row", html)
        self.assertNotIn("Add short answer row", html)
        self.assertNotIn("Add long answer row", html)
