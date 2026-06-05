"""
CDP edit section 9: Assessment Plan column headers (Theory / Practical).
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.models import CDPDocument

User = get_user_model()


class CDPAssessmentPlanHeadersTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="cdp_asmt_h",
            email="cdp_asmt_h@example.com",
            password="pw-asmt-h",
        )
        self.doc = CDPDocument.objects.create(
            owner=self.user,
            course_code="ASMT1",
            course_title="Assessment header test",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=default_cdp_data(),
        )

    def test_edit_page_renders_assessment_plan_column_headers(self):
        self.client.login(username="cdp_asmt_h", password="pw-asmt-h")
        r = self.client.get(reverse("cdp_edit", args=[self.doc.id]))
        self.assertEqual(r.status_code, 200)
        # Headers appear for both Theory and Practical blocks
        self.assertContains(r, "Assessment Components")
        self.assertContains(r, "Weightage %")
        self.assertContains(r, "Learning Outcomes Mapping")
        content = r.content.decode()
        self.assertGreaterEqual(content.count("Learning Outcomes Mapping"), 2)

    def test_assessment_add_remove_actions_still_present(self):
        self.client.login(username="cdp_asmt_h", password="pw-asmt-h")
        r = self.client.get(reverse("cdp_edit", args=[self.doc.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Add theory component")
        self.assertContains(r, "Add practical component")


class CDPAssessmentPlanHeadersRegressionTests(TestCase):
    """Adjacent: unrelated CDP edit sections still render."""

    def test_section_9_heading_present(self):
        user = User.objects.create_user(username="cdp_reg", email="cdp_reg@e.com", password="pw")
        doc = CDPDocument.objects.create(
            owner=user,
            course_code="R1",
            course_title="T",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=default_cdp_data(),
        )
        self.client.login(username="cdp_reg", password="pw")
        r = self.client.get(reverse("cdp_edit", args=[doc.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "9) Assessment Plan")
