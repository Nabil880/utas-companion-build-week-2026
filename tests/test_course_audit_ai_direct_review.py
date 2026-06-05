"""CA-AI-3A — direct source-rich Course Audit AI review."""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from apps.accounts.models import Role, StaffProfile
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.ai_direct_review import (
    DIRECT_BUNDLE_SCHEMA,
    DIRECT_REVIEW_SCHEMA,
    PC_CRITERIA,
    CC_CRITERIA,
    build_direct_review_packet,
    execute_course_audit_direct_pipeline,
    map_direct_review_to_legacy_result,
    select_direct_material_units,
    validate_and_normalize_direct_review,
)
from apps.course_audit.ai_review_v2_pipeline import PC_CRITERIA as V2_PC
from apps.course_audit.models import CourseAuditRequest
from apps.workflows.models import WorkflowInstance

User = get_user_model()


def _synthetic_slides(n: int, *, prefix: str = "Topic") -> list[dict]:
    out = []
    for i in range(1, n + 1):
        out.append(
            {
                "file": "course.pptx",
                "unit": f"slide {i}",
                "heading": f"{prefix} {i} — learning outcomes and CLO focus",
                "text": f"Detailed lecture content for slide {i} covering database concepts and SQL topic {i}.",
                "captions": [],
                "category": "",
            }
        )
    return out


def _direct_review_fixture(**pc_patch) -> dict:
    pc = {
        crit: {"rating": "meet", "remarks": f"Remarks {crit}.", "evidence": f"Evidence {crit}."}
        for crit in PC_CRITERIA
    }
    pc.update(pc_patch)
    cc = {
        crit: {"answer": "yes", "remarks": f"CC {crit}.", "evidence": f"CC evidence {crit}."}
        for crit in CC_CRITERIA
    }
    return {
        "schema_version": DIRECT_REVIEW_SCHEMA,
        "overall_summary": "Summary.",
        "pc_notes": "",
        "cc_notes": "",
        "severity": "medium",
        "action_items": [],
        "pc_review": pc,
        "cc_review": cc,
    }


class DirectPacketTests(SimpleTestCase):
    def test_packet_includes_substantial_direct_source_text(self):
        slides = _synthetic_slides(40)
        cdp_bundle = {
            "course": {"course_code": "EGCO3120", "course_title": "DBMS", "semester": "S", "academic_year": "25"},
            "goals_text": "Goal",
            "clos_table": "CLO1: design databases",
            "weekly": {
                "theory_rows": [{"week": "1", "topic": "SQL normalization", "methods": "Lecture", "assessment": ""}],
                "practical_rows": [],
            },
        }
        wf = WorkflowInstance(workflow_type="COURSE_AUDIT", status="IN_PROGRESS", created_by_id=1)
        req = CourseAuditRequest(
            id=99,
            workflow=wf,
            course=Course(code="EGCO3120", title="DBMS", unit="EECE"),
        )
        with override_settings(COURSE_AUDIT_AI_DIRECT_MAX_CHARS=80_000):
            packet, summary = build_direct_review_packet(
                request=req,
                cdp_bundle=cdp_bundle,
                theory_current=slides,
                theory_previous=None,
                lab_current=None,
                lab_previous=None,
            )
        self.assertGreaterEqual(summary["direct_material_chars_sent"], 5000)
        self.assertEqual(summary["slides_pages_extracted"], 40)
        self.assertFalse(summary["cap_applied"])
        expanded = packet["material_source"]["expanded_units"]
        self.assertGreater(len(expanded), 10)
        self.assertIn("slide 1", expanded[0]["unit"])
        self.assertIn("course.pptx", expanded[0]["file_label"])

    def test_select_preserves_slide_labels(self):
        units = []
        for i in range(1, 6):
            units.append(
                {
                    "bucket": "THEORY_CURRENT",
                    "file": "f.pptx",
                    "file_label": "f.pptx",
                    "unit": f"slide {i}",
                    "heading": f"H{i}",
                    "text": "x" * 400,
                    "captions": [],
                    "category": "",
                    "_file_index": 0,
                    "_unit_index": i - 1,
                    "_total_in_file": 5,
                }
            )
        _cm, expanded, chars, cap = select_direct_material_units(units, keywords={"sql"}, max_chars=50_000)
        self.assertGreater(chars, 1000)
        self.assertTrue(any("slide" in u["unit"] for u in expanded))


class DirectValidationMergeTests(SimpleTestCase):
    def test_updated_vs_previous_not_applicable_without_previous(self):
        raw = _direct_review_fixture()
        raw["pc_review"]["updated_vs_previous"] = {
            "rating": "meet",
            "remarks": "",
            "evidence": "Current file course.pptx slide 11 shows updates.",
        }
        norm = validate_and_normalize_direct_review(raw, has_previous_materials=False)
        row = norm["pc_review"]["updated_vs_previous"]
        self.assertEqual(row["rating"], "not_applicable")
        self.assertNotIn("slide 11", row["evidence"].lower())

    def test_innovative_methods_distinguishes_cdp_from_uploads(self):
        raw = _direct_review_fixture()
        raw["pc_review"]["innovative_methods"] = {
            "rating": "below",
            "remarks": "CDP plans Kahoot.",
            "evidence": "CDP states Kahoot quizzes, but uploaded materials do not show Kahoot activities.",
        }
        norm = validate_and_normalize_direct_review(raw, has_previous_materials=True)
        self.assertIn("cdp", norm["pc_review"]["innovative_methods"]["evidence"].lower())

    def test_forbidden_labels_stripped(self):
        raw = _direct_review_fixture()
        raw["pc_review"]["coverage_vs_outcomes"] = {
            "rating": "below",
            "remarks": "Risks: confusion",
            "evidence": "Gaps: SQL\nSources checked: a.pptx slide 1",
        }
        norm = validate_and_normalize_direct_review(raw, has_previous_materials=True)
        combined = (
            norm["pc_review"]["coverage_vs_outcomes"]["evidence"]
            + norm["pc_review"]["coverage_vs_outcomes"]["remarks"]
        ).lower()
        self.assertNotIn("gaps:", combined)
        self.assertNotIn("sources checked:", combined)
        self.assertNotIn("risks:", combined)

    def test_merge_preserves_model_citations_without_appending_global_tail(self):
        cited = "Handouts_DBMS.pptx slide 11 explains DBMS definitions."
        raw = _direct_review_fixture()
        raw["pc_review"]["coverage_vs_outcomes"]["evidence"] = cited
        legacy = map_direct_review_to_legacy_result(raw, has_previous_materials=True)
        cov = next(r for r in legacy["pc_review"] if r["criterion"] == "coverage_vs_outcomes")
        self.assertEqual(cov["evidence"], cited)
        self.assertNotIn("Sources checked:", cov["evidence"])

    def test_merge_does_not_rewrite_unrelated_criteria(self):
        raw = _direct_review_fixture()
        raw["pc_review"]["coverage_vs_outcomes"]["evidence"] = "Coverage evidence slide 11."
        raw["pc_review"]["logical_sequence"]["evidence"] = "Sequence evidence slide 20."
        legacy = map_direct_review_to_legacy_result(raw, has_previous_materials=True)
        cov = next(r for r in legacy["pc_review"] if r["criterion"] == "coverage_vs_outcomes")
        seq = next(r for r in legacy["pc_review"] if r["criterion"] == "logical_sequence")
        self.assertNotEqual(cov["evidence"], seq["evidence"])


class DirectPipelineIntegrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role = Role.objects.create(key="PROGRAM_COORDINATOR", name="PC")
        cls.user = User.objects.create_user(username="direct_pc", email="d@example.com", password="pw")
        StaffProfile.objects.create(
            user=cls.user,
            name="PC",
            email=cls.user.email,
            role=cls.role,
            branch="MUSCAT",
            unit="EECE",
            specialization="CE",
        )
        cls.course = Course.objects.create(code="EGCO9001", title="Direct Audit", unit="EECE", active=True)
        cls.cdp = CDPDocument.objects.create(
            owner=cls.user,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            data={},
        )

    def _request(self) -> CourseAuditRequest:
        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course.code},
            created_by=self.user,
        )
        return CourseAuditRequest.objects.create(
            workflow=wf,
            course=self.course,
            cdp_document=self.cdp,
            created_by=self.user,
            status="SENT_TO_PC",
            pc_assigned_to=self.user,
        )

    def test_execute_direct_pipeline_returns_bundle_and_legacy(self):
        req = self._request()
        slides = _synthetic_slides(8)

        def canned(messages, *, purpose, correlation_id=None, model=None, timeout=None):
            self.assertEqual(purpose, "course_audit_ai_direct_review")
            out = _direct_review_fixture(
                coverage_vs_outcomes={
                    "rating": "meet",
                    "remarks": "OK",
                    "evidence": "course.pptx slide 3 covers normalization.",
                },
            )
            return out, "gpt-test-direct"

        with patch("apps.course_audit.services.load_upload_corpora", return_value=(slides, None, None, None)):
            legacy, bundle, mu = execute_course_audit_direct_pipeline(
                req,
                self.user,
                correlation_id="t",
                call_json=canned,
            )
        self.assertEqual(mu, "gpt-test-direct")
        self.assertEqual(bundle["schema_version"], DIRECT_BUNDLE_SCHEMA)
        self.assertIn("source_packet_summary", bundle)
        self.assertGreater(bundle["source_packet_summary"]["direct_material_chars_sent"], 500)
        self.assertEqual(legacy["overall_summary"], "Summary.")
        self.assertEqual(len(legacy["pc_review"]), len(V2_PC))
