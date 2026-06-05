import zipfile
from io import BytesIO
import importlib.util

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.course_audit_form_docx import render_course_audit_form_docx
from apps.course_audit.models import CourseAuditRequest
from apps.course_audit.result_normalization import normalize_course_audit_result
from apps.workflows.models import WorkflowInstance


User = get_user_model()


class CourseAuditResultsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        lecturer_role = Role.objects.create(key="LECTURER", name="Lecturer")
        cls.creator = User.objects.create_user(
            username="audit_creator",
            email="audit_creator@example.com",
            password="pass-course-audit",
            first_name="Audit",
            last_name="Creator",
        )
        StaffProfile.objects.create(
            user=cls.creator,
            name="Audit Creator",
            email=cls.creator.email,
            role=lecturer_role,
            branch="MUSCAT",
            unit="EECE",
        )
        cls.course = Course.objects.create(
            code="EGCO4999",
            title="Course Audit Results",
            unit="EECE",
            active=True,
        )
        cls.cdp = CDPDocument.objects.create(
            owner=cls.creator,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            data={},
        )

    def _request_with_result(self, result):
        workflow = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course.code, "cdp_document_id": self.cdp.id},
            created_by=self.creator,
        )
        return CourseAuditRequest.objects.create(
            workflow=workflow,
            course=self.course,
            cdp_document=self.cdp,
            created_by=self.creator,
            status="PC_SIGNED",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
            audit_result_json=result,
        )

    def test_normalize_course_audit_result_infers_cc_yes_no(self):
        result = normalize_course_audit_result(
            {
                "cc_review": [
                    {
                        "criterion": "template_utilized",
                        "remarks": "Handouts appear as ad-hoc lecture slides without a formal template.",
                        "evidence": "No visible template header/footer.",
                    },
                    {
                        "criterion": "organization",
                        "remarks": "Logical grouping into modules aids organization.",
                        "evidence": "Content is divided into modules with headings.",
                    },
                ]
            }
        )

        self.assertEqual(result["cc_review"][0]["yes_no"], "no")
        self.assertEqual(result["cc_review"][1]["yes_no"], "yes")

    def test_course_audit_detail_renders_normalized_cc_yes_no_badges(self):
        req = self._request_with_result(
            {
                "overall_summary": "OK",
                "cc_review": [
                    {
                        "criterion": "template_utilized",
                        "remarks": "Handouts appear as ad-hoc lecture slides without a formal template.",
                        "evidence": "No visible template header/footer.",
                    },
                    {
                        "criterion": "organization",
                        "remarks": "Logical grouping into modules aids organization.",
                        "evidence": "Content is divided into modules with headings.",
                    },
                ],
            }
        )

        self.client.login(username=self.creator.username, password="pass-course-audit")
        response = self.client.get(reverse("course_audit_detail", args=[req.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "YES")
        self.assertContains(response, "NO")

    def test_course_audit_docx_renders_cc_yes_no_ticks_from_normalized_result(self):
        if importlib.util.find_spec("docxtpl") is None:
            self.skipTest("docxtpl is not installed in this test environment")
        template_path = "media/course_audit_templates/course_audit_form_template.docx"
        raw = render_course_audit_form_docx(
            template_path=template_path,
            audit_json=normalize_course_audit_result(
                {
                    "overall_summary": "OK",
                    "cc_review": [
                        {
                            "criterion": "template_utilized",
                            "remarks": "Handouts appear as ad-hoc lecture slides without a formal template.",
                            "evidence": "No visible template header/footer.",
                        },
                        {
                            "criterion": "linguistic_clarity",
                            "remarks": "Language is clear and understandable.",
                            "evidence": "Text is grammatically correct and readable.",
                        },
                    ],
                }
            ),
            cdp_snapshot={
                "course_code": self.course.code,
                "course_title": self.course.title,
                "semester": "Spring",
                "academic_year": "2025-26",
                "materials": {"has_ppt": False, "has_pdf": False, "has_lab_manual": False},
            },
            specialization="",
            unit="",
        )

        with zipfile.ZipFile(BytesIO(raw)) as zf:
            xml = zf.read("word/document.xml").decode("utf-8", errors="ignore")

        self.assertIn("☑", xml)
        self.assertGreaterEqual(xml.count("☑"), 2)
