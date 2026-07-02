"""
CDP Builder Phase 3: course-type-based practical/lab conditional behavior.
"""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.catalog.course_practical_lab import course_has_practical_lab_component
from apps.catalog.models import Course
from apps.cdp_builder.ai_jobs import create_cdp_ai_review_job
from apps.cdp_builder.ai_review_v3_payload import parse_cdp_input_payload
from apps.cdp_builder.ai_review_v3_pipeline import run_cdp_ai_review_v3_pipeline
from apps.cdp_builder.cdp_data import default_cdp_data
from apps.cdp_builder.cdp_docx import _assessment_plan_row_count
from apps.cdp_builder.cdp_practical_lab import cdp_requires_practical_lab_component
from apps.cdp_builder.models import CDPAIReviewJob, CDPDocument
from tests.cdp_ai_v3_fixtures import openai_json_side_effect_for_owner

User = get_user_model()


class CoursePracticalLabHelperTests(TestCase):
    def test_type_4_has_no_practical_lab(self):
        course = Course.objects.create(code="T4", title="Type 4 course", course_type=4)
        self.assertFalse(course_has_practical_lab_component(course))

    def test_type_1_has_practical_lab(self):
        course = Course.objects.create(code="T1", title="Type 1 course", course_type=1)
        self.assertTrue(course_has_practical_lab_component(course))

    def test_missing_course_returns_none(self):
        self.assertIsNone(course_has_practical_lab_component(None))

    def test_cdp_without_catalog_course_preserves_legacy_behavior(self):
        user = User.objects.create_user(username="nopcat", email="nop@e.com", password="pw")
        doc = CDPDocument.objects.create(
            owner=user,
            course_code="UNKNOWN999",
            course_title="No catalog",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=default_cdp_data(),
        )
        self.assertTrue(cdp_requires_practical_lab_component(doc))


class CDPPracticalEditUiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username="pract_ui", email="pract_ui@e.com", password="pw-pract")
        cls.course_no_lab = Course.objects.create(code="NOLAB1", title="Theory-only type 4", course_type=4)
        cls.course_with_lab = Course.objects.create(code="WITHLAB1", title="Lab course type 1", course_type=1)

    def _doc(self, code):
        return CDPDocument.objects.create(
            owner=self.user,
            course_code=code,
            course_title=f"CDP {code}",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=default_cdp_data(),
        )

    def test_edit_hides_practical_sections_for_no_lab_course_type(self):
        doc = self._doc("NOLAB1")
        self.client.login(username="pract_ui", password="pw-pract")
        r = self.client.get(reverse("cdp_edit", args=[doc.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "does not require a practical weekly distribution")
        self.assertContains(r, 'id="cdp-practical-lab-required"')
        self.assertContains(r, "false")

    def test_edit_shows_practical_sections_for_lab_course_type(self):
        doc = self._doc("WITHLAB1")
        self.client.login(username="pract_ui", password="pw-pract")
        r = self.client.get(reverse("cdp_edit", args=[doc.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "7) Weekly Distribution of Topics (Practical)")
        self.assertContains(r, "Add practical component")

    def test_save_preserves_legacy_practical_json_for_no_lab_course(self):
        doc = self._doc("NOLAB1")
        legacy_practical = [{"topic": "Legacy lab", "week_no": "1"}]
        legacy_assessments = [{"no": 1, "component": "Lab final", "weightage_percent": "10", "clos_covered": "CLO1"}]
        doc.data["weekly_practical"] = legacy_practical
        doc.data["assessments_practical"] = legacy_assessments
        doc.save(update_fields=["data"])
        self.client.login(username="pract_ui", password="pw-pract")
        # Omit practical JSON hidden fields (as when sections are hidden) — restore keeps legacy rows.
        r = self.client.post(
            reverse("cdp_edit", args=[doc.id]),
            {
                "course_code": "NOLAB1",
                "course_title": doc.course_title,
                "academic_year": "2025-26",
                "semester_term": "Fall",
                "weekly_theory_json": "[]",
                "assessments_theory_json": "[]",
                "faculty_json": "[]",
                "prepared_by_json": "[]",
            },
        )
        self.assertEqual(r.status_code, 302)
        doc.refresh_from_db()
        self.assertEqual(doc.data.get("weekly_practical"), legacy_practical)
        self.assertEqual(doc.data.get("assessments_practical"), legacy_assessments)


class CDPPracticalDocxTests(TestCase):
    def test_assessment_plan_row_count_excludes_practical_when_disabled(self):
        data = {
            "assessments_theory": [{"component": "Mid", "weightage_percent": "20"}],
            "assessments_practical": [{"component": "Lab", "weightage_percent": "30"}],
        }
        with_practical = _assessment_plan_row_count(data, include_practical=True)
        without = _assessment_plan_row_count(data, include_practical=False)
        self.assertGreater(with_practical, without)

    @patch("apps.cdp_builder.cdp_docx.replace_placeholders_in_document")
    @patch("apps.cdp_builder.cdp_docx._fill_approved_by_table")
    @patch("apps.cdp_builder.cdp_docx._fill_objectives_clos_table")
    @patch("apps.cdp_builder.cdp_docx._fill_prepared_by_table")
    @patch("apps.cdp_builder.cdp_docx._fill_course_description_block")
    @patch("apps.cdp_builder.cdp_docx._fill_faculty_and_schedule_block")
    @patch("apps.cdp_builder.cdp_docx._fill_course_type_block")
    @patch("apps.cdp_builder.cdp_docx._load_document_from_bytes")
    @patch("apps.cdp_builder.cdp_docx._fill_weekly_practical_table")
    @patch("apps.cdp_builder.cdp_docx._remove_placeholder_paragraph")
    @patch("apps.cdp_builder.cdp_docx._fill_assessment_plan_table")
    @patch("apps.cdp_builder.cdp_docx._fill_weekly_theory_table")
    @patch("apps.cdp_builder.cdp_docx.fill_docx_by_cell_map")
    @patch("apps.cdp_builder.cdp_docx.get_template_path")
    def test_build_docx_omits_practical_for_no_lab_course(
        self,
        mock_template_path,
        mock_fill_cell,
        _mock_theory,
        mock_assessment,
        mock_remove,
        mock_practical,
        mock_load,
        *_early_fills,
    ):
        from pathlib import Path
        from unittest.mock import MagicMock

        from apps.cdp_builder.cdp_docx import CDP_TEMPLATE_CELL_MAP, build_cdp_docx

        mock_template_path.return_value = MagicMock(exists=lambda: True)
        mock_fill_cell.return_value = b"docx-bytes"
        mock_word_doc = MagicMock()
        mock_word_doc.save = MagicMock(side_effect=lambda buf: buf.write(b"x"))
        mock_load.return_value = mock_word_doc

        user = User.objects.create_user(username="docx_nl", email="docx_nl@e.com", password="pw")
        Course.objects.create(code="DOCXNOLAB", title="Type 4", course_type=4)
        doc = CDPDocument.objects.create(
            owner=user,
            course_code="DOCXNOLAB",
            course_title="No lab export",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data={
                **default_cdp_data(),
                "weekly_practical": [{"topic": "Should not export"}],
                "assessments_practical": [{"component": "Lab", "weightage_percent": "10"}],
            },
        )
        if not CDP_TEMPLATE_CELL_MAP:
            self.skipTest("CDP template cell map not configured in this environment.")
        build_cdp_docx(doc)
        mock_practical.assert_not_called()
        mock_remove.assert_called_once()
        _, kwargs = mock_assessment.call_args
        self.assertFalse(kwargs.get("include_practical", True))

    @patch("apps.cdp_builder.cdp_docx.replace_placeholders_in_document")
    @patch("apps.cdp_builder.cdp_docx._fill_approved_by_table")
    @patch("apps.cdp_builder.cdp_docx._fill_objectives_clos_table")
    @patch("apps.cdp_builder.cdp_docx._fill_prepared_by_table")
    @patch("apps.cdp_builder.cdp_docx._fill_course_description_block")
    @patch("apps.cdp_builder.cdp_docx._fill_faculty_and_schedule_block")
    @patch("apps.cdp_builder.cdp_docx._fill_course_type_block")
    @patch("apps.cdp_builder.cdp_docx._load_document_from_bytes")
    @patch("apps.cdp_builder.cdp_docx._fill_weekly_practical_table")
    @patch("apps.cdp_builder.cdp_docx._remove_placeholder_paragraph")
    @patch("apps.cdp_builder.cdp_docx._fill_assessment_plan_table")
    @patch("apps.cdp_builder.cdp_docx._fill_weekly_theory_table")
    @patch("apps.cdp_builder.cdp_docx.fill_docx_by_cell_map")
    @patch("apps.cdp_builder.cdp_docx.get_template_path")
    def test_build_docx_includes_practical_for_lab_course(
        self,
        mock_template_path,
        mock_fill_cell,
        _mock_theory,
        mock_assessment,
        mock_remove,
        mock_practical,
        mock_load,
        *_early_fills,
    ):
        from pathlib import Path
        from unittest.mock import MagicMock

        from apps.cdp_builder.cdp_docx import CDP_TEMPLATE_CELL_MAP, build_cdp_docx

        mock_template_path.return_value = MagicMock(exists=lambda: True)
        mock_fill_cell.return_value = b"docx-bytes"
        mock_word_doc = MagicMock()
        mock_word_doc.save = MagicMock(side_effect=lambda buf: buf.write(b"x"))
        mock_load.return_value = mock_word_doc

        user = User.objects.create_user(username="docx_lab", email="docx_lab@e.com", password="pw")
        Course.objects.create(code="DOCXLAB", title="Type 1", course_type=1)
        doc = CDPDocument.objects.create(
            owner=user,
            course_code="DOCXLAB",
            course_title="Lab export",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=default_cdp_data(),
        )
        if not CDP_TEMPLATE_CELL_MAP:
            self.skipTest("CDP template cell map not configured in this environment.")
        build_cdp_docx(doc)
        mock_practical.assert_called_once()
        mock_remove.assert_not_called()
        _, kwargs = mock_assessment.call_args
        self.assertTrue(kwargs.get("include_practical", False))


class CDPPracticalAiPayloadTests(TestCase):
    def test_payload_zeros_practical_when_not_applicable(self):
        parsed = parse_cdp_input_payload(
            {
                "course_code": "X",
                "weekly_theory": [{"week_no": "1", "topic": "T"}],
                "weekly_practical": [{"week_no": "1", "topic": "P"}],
                "assessments_practical": [{"component": "Lab"}],
                "practical_lab_applicable": False,
            }
        )
        self.assertFalse(parsed["practical_lab_applicable"])
        self.assertEqual(parsed["practical_row_count"], 0)
        self.assertEqual(parsed["weekly_practical_rows"], [])
        self.assertEqual(parsed["assessment_plan_practical"], [])

    @patch("apps.platform_ai.client.call_openai_chat_json", side_effect=openai_json_side_effect_for_owner())
    def test_pipeline_skips_practical_api_stage_for_no_lab_course(self, mock_json):
        user = User.objects.create_user(username="ai_nl", email="ai_nl@e.com", password="pw")
        Course.objects.create(code="AINOLAB", title="Type 4", course_type=4)
        doc = CDPDocument.objects.create(
            owner=user,
            course_code="AINOLAB",
            course_title="AI no lab",
            semester="Fall",
            academic_year="2025-26",
            status="DRAFT",
            data=default_cdp_data(),
        )
        job = create_cdp_ai_review_job(
            cdp_document=doc,
            requested_by=user,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            input_payload_json={
                **default_cdp_data(),
                "course_code": "AINOLAB",
                "course_title": "AI no lab",
                "practical_lab_applicable": False,
            },
        )
        bundle, _text, _model = run_cdp_ai_review_v3_pipeline(job)
        self.assertEqual(mock_json.call_count, 4)
        practical = bundle["stages"]["practical_evidence"]
        self.assertEqual(practical["row_reviews"], [])
        self.assertIn("Not applicable", practical["overall_practical_judgement"])
