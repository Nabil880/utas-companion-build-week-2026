"""Footer placeholder context for Exam Moderation DOCX exports (EM-R3)."""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.exam_moderation.exam_forms_docx import build_exam_forms_text_context
from apps.exam_moderation.exam_forms_services import get_or_create_exam_forms_export
from apps.exam_moderation.footer_context import build_exam_moderation_footer_context
from apps.exam_moderation.models import ExamModerationExamFormsExport, ExamModerationRequest
from apps.exam_moderation.moderation_form_docx import build_moderation_form_docx_context
from apps.exam_moderation.tos_docx import build_tos_docx_context

User = get_user_model()

FOOTER_KEYS = (
    "footer_institution_code",
    "footer_branch_code",
    "footer_unit_code",
    "footer_department_code",
    "footer_course_code",
    "footer_report_code",
    "footer_semester_code",
    "footer_academic_year",
    "footer_effective_date",
    "footer_generated_date",
    "footer_document_code",
    "footer_full_text",
)


class ExamModerationFooterContextTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="em_footer_owner",
            email="em_footer_owner@example.com",
            password="pw-footer",
        )
        StaffProfile.objects.create(
            user=self.owner,
            name="Lecturer",
            email=self.owner.email,
            branch=UtasBranch.MUSCAT,
        )
        self.course = Course.objects.create(
            code="EGCO3120",
            title="Sample Course",
            unit="EECE",
            department="Applied Computing and Engineering",
            specialization="Computer Engineering",
            active=True,
        )
        self.req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            source_type="COURSE_DB",
            source_course=self.course,
            semester="2",
            academic_year="2025-26",
            unit="EECE",
            course_code="EGCO3120",
            course_title="Sample Course",
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_APPROVED",
        )

    def _assert_footer_fields(self, ctx: dict, *, report_code: str) -> None:
        for key in FOOTER_KEYS:
            self.assertIn(key, ctx, msg=f"missing {key}")
            self.assertTrue(str(ctx[key]).strip(), msg=f"empty {key}")
        self.assertEqual(ctx["footer_institution_code"], "UTAS")
        self.assertEqual(ctx["footer_branch_code"], "MCT")
        self.assertEqual(ctx["footer_unit_code"], "EECE")
        self.assertEqual(ctx["footer_course_code"], "EGCO3120")
        self.assertEqual(ctx["footer_report_code"], report_code)
        self.assertIn("UTAS_MCT", ctx["footer_document_code"])
        self.assertIn("EGCO3120", ctx["footer_document_code"])
        self.assertIn(report_code, ctx["footer_document_code"])
        self.assertIn("Effective Date:", ctx["footer_full_text"])

    def test_footer_helper_composes_expected_tokens(self):
        ctx = build_exam_moderation_footer_context(self.req, report_code="TOS")
        self._assert_footer_fields(ctx, report_code="TOS")

    def test_tos_context_includes_footer_fields(self):
        text, _images = build_tos_docx_context(self.req)
        self._assert_footer_fields(text, report_code="TOS")

    def test_moderation_form_context_includes_footer_fields(self):
        text, _images = build_moderation_form_docx_context(self.req)
        self._assert_footer_fields(text, report_code="EMF")

    def test_exam_forms_context_includes_footer_fields(self):
        export = get_or_create_exam_forms_export(self.req, user=self.owner)
        export.students_json = [
            {"student_number": "12345678", "student_name": "Student One", "section_number": "1", "attending": True},
        ]
        export.status = ExamModerationExamFormsExport.STATUS_ATTENDANCE_CONFIRMED
        export.save()
        ctx = build_exam_forms_text_context(self.req, export)
        self._assert_footer_fields(ctx, report_code="EXM")
