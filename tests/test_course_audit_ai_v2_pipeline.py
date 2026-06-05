"""Course Audit AI v2 staged pipeline (CA-AI-2B + CA-AI-2G)."""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.accounts.models import Committee, CommitteeMembership, Role, StaffProfile
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.ai_final_review import FINAL_REVIEW_SCHEMA
from apps.course_audit.ai_review_v2_pipeline import (
    CC_CRITERIA,
    CourseAuditAIPipelineError,
    PC_CRITERIA,
    build_material_inventory_v1,
    execute_course_audit_ai_v2_pipeline,
    merge_course_audit_v2_outputs_to_legacy_result,
)
from apps.course_audit.models import CourseAuditAIJob, CourseAuditRequest
from apps.course_audit.result_normalization import normalize_course_audit_result
from apps.platform_ai.errors import AIErrorCode, PlatformAIError
from apps.workflows.models import WorkflowInstance

User = get_user_model()


def _final_review_payload() -> dict:
    return {
        "schema_version": FINAL_REVIEW_SCHEMA,
        "overall_summary": "Ready for PC/CC review.",
        "pc_notes": "",
        "cc_notes": "",
        "severity": "medium",
        "action_items": ["Upload lab objectives"],
        "pc_review": {
            crit: {
                "rating": "meet" if crit != "updated_vs_previous" else "not_applicable",
                "remarks": f"Remarks for {crit}.",
                "evidence": f"Evidence for {crit}.",
            }
            for crit in PC_CRITERIA
        },
        "cc_review": {
            crit: {
                "answer": "yes",
                "remarks": f"CC remarks for {crit}.",
                "evidence": f"CC evidence for {crit}.",
            }
            for crit in CC_CRITERIA
        },
    }


class MergeAndNormalizeTests(SimpleTestCase):
    def test_merge_maps_final_review_directly(self):
        final = _final_review_payload()
        bundle = {
            "course_audit_final_review_v2": final,
            "material_inventory": {"corpus_stats": {"lecture_previous_chunks": 0}},
        }
        legacy = merge_course_audit_v2_outputs_to_legacy_result(bundle)
        cov = next(r for r in legacy["pc_review"] if r["criterion"] == "coverage_vs_outcomes")
        self.assertEqual(cov["evidence"], final["pc_review"]["coverage_vs_outcomes"]["evidence"])
        self.assertNotIn("Sources checked:", cov["evidence"])

    def test_merge_preserves_pc_cc_keys_and_passes_normalize(self):
        bundle = {
            "course_audit_final_review_v2": _final_review_payload(),
            "material_inventory": {"corpus_stats": {}},
        }
        legacy = merge_course_audit_v2_outputs_to_legacy_result(bundle)
        norm = normalize_course_audit_result(legacy)
        self.assertEqual([r["criterion"] for r in norm["pc_review"]], list(PC_CRITERIA))
        self.assertEqual([r["criterion"] for r in norm["cc_review"]], list(CC_CRITERIA))
        self.assertEqual(norm["overall_summary"], "Ready for PC/CC review.")
        self.assertEqual(norm["action_items"], ["Upload lab objectives"])

    def test_material_inventory_counts_pages(self):
        chunks = [
            {
                "file": "a.pdf",
                "unit": "page 1",
                "heading": "x",
                "text": "hello",
                "captions": [],
                "category": "",
            },
            {
                "file": "a.pdf",
                "unit": "page 2",
                "heading": "",
                "text": "",
                "captions": [],
                "category": "",
            },
        ]
        inv = build_material_inventory_v1(
            theory_current=chunks,
            theory_previous=None,
            lab_current=None,
            lab_previous=None,
        )
        self.assertEqual(inv["schema_version"], "material_inventory_v1")
        self.assertEqual(inv["corpus_stats"]["lecture_current_chunks"], 2)
        self.assertEqual(len(inv["files"]), 1)
        self.assertEqual(inv["files"][0]["pages_or_slides"], 2)


class CourseAuditAiV2PipelineIntegrationTests(TestCase):
    """Pipeline + job wiring with injected ``call_json`` (no OpenAI HTTP)."""

    @classmethod
    def setUpTestData(cls):
        cls.pc_role = Role.objects.create(key="PROGRAM_COORDINATOR", name="Program Coordinator")
        cls.lecturer_role = Role.objects.create(key="LECTURER", name="Lecturer")
        cls.curriculum_committee, _ = Committee.objects.get_or_create(
            name="Curriculum Committee CAIV2",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            defaults={"active": True},
        )

        cls.creator = User.objects.create_user(
            username="ca_v2_creator",
            email="ca-v2-creator@example.com",
            password="pw",
        )
        cls.pc = User.objects.create_user(
            username="ca_v2_pc",
            email="ca-v2-pc@example.com",
            password="pw",
        )
        StaffProfile.objects.create(
            user=cls.creator,
            name="Creator",
            email=cls.creator.email,
            role=cls.lecturer_role,
            branch="MUSCAT",
            unit="EECE",
            specialization="Computer Engineering",
        )
        StaffProfile.objects.create(
            user=cls.pc,
            name="PC",
            email=cls.pc.email,
            role=cls.pc_role,
            branch="MUSCAT",
            unit="EECE",
            specialization="Computer Engineering",
        )
        cls.cc = User.objects.create_user(
            username="ca_v2_cc",
            email="ca-v2-cc@example.com",
            password="pw",
        )
        cc_prof = StaffProfile.objects.create(
            user=cls.cc,
            name="CC",
            email=cls.cc.email,
            branch="MUSCAT",
            unit="EECE",
            specialization="Computer Engineering",
        )
        CommitteeMembership.objects.create(
            committee=cls.curriculum_committee,
            staff_profile=cc_prof,
            role="MEMBER",
        )
        cls.course = Course.objects.create(
            code="EGCO8888",
            title="Course Audit AI V2",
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
            data={"faculty": [{"name": "Creator", "email": cls.creator.email}]},
        )

    def _sent_to_pc_request(self) -> CourseAuditRequest:
        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={"course_code": self.course.code, "cdp_document_id": self.cdp.id},
            created_by=self.creator,
        )
        return CourseAuditRequest.objects.create(
            workflow=wf,
            course=self.course,
            cdp_document=self.cdp,
            created_by=self.creator,
            status="SENT_TO_PC",
            audit_truth_snapshot_json={},
            audit_input_snapshot_json={},
            pc_assigned_to=self.pc,
            cc_assigned_to=self.cc,
        )

    def _fake_chunks(self):
        return (
            [
                {
                    "file": "handout.pdf",
                    "unit": "page 1",
                    "heading": "Intro",
                    "text": "Course topic one two.",
                    "captions": [],
                    "category": "",
                }
            ],
            None,
            None,
            None,
        )

    def _canned_call_json(self, messages, *, purpose, correlation_id=None, model=None, timeout=None):
        if "stage_chunk_map" in purpose:
            out = {
                "schema_version": "course_audit_chunk_evidence_map_v1",
                "reviewed_chunks": ["THEORY_CURRENT|handout.pdf|0"],
                "material_topics_detected": ["intro"],
                "matched_cdp_rows": [],
                "practical_evidence_detected": "no",
                "assessment_evidence_detected": "partial",
                "cdps_topics_not_found_in_this_batch": [],
                "concerns_for_pc_checklist": [],
                "concerns_for_cc_checklist": [],
                "limitations": [],
            }
        elif "stage_1_material_overview" in purpose:
            out = {
                "schema_version": "course_audit_material_overview_v1",
                "topic_sketch": ["topic"],
                "week_guesses": [],
                "coverage_notes": [],
                "limitations": [],
                "confidence": "medium",
            }
        elif "stage_2_cdp_alignment" in purpose:
            out = {
                "schema_version": "course_audit_cdp_alignment_v1",
                "theory_rows": [],
                "practical_rows": [],
                "clo_ga_alignment": [],
                "missing_or_weak_evidence": [],
                "refs": [],
            }
        elif "stage_final_review" in purpose:
            out = _final_review_payload()
        else:
            raise AssertionError(f"unexpected purpose {purpose}")
        return out, "gpt-test-model"

    def test_execute_pipeline_returns_legacy_and_bundle(self):
        req = self._sent_to_pc_request()
        c0, c_prev, c_lab, c_lab_prev = self._fake_chunks()
        with patch(
            "apps.course_audit.services.load_upload_corpora",
            return_value=(c0, c_prev, c_lab, c_lab_prev),
        ):
            legacy, bundle, mu = execute_course_audit_ai_v2_pipeline(
                req,
                self.pc,
                correlation_id="corr-test",
                call_json=self._canned_call_json,
            )
        self.assertEqual(mu, "gpt-test-model")
        self.assertEqual(bundle["model_used"], "gpt-test-model")
        self.assertIn("material_evidence_matrix", bundle)
        self.assertIn("course_audit_final_review_v2", bundle)
        self.assertEqual(legacy["overall_summary"], "Ready for PC/CC review.")
        self.assertEqual(
            legacy["pc_review"][0]["evidence"],
            bundle["course_audit_final_review_v2"]["pc_review"][PC_CRITERIA[0]]["evidence"],
        )

    def test_course_audit_ai_job_model_has_pipeline_outputs_default_empty(self):
        req = self._sent_to_pc_request()
        job = CourseAuditAIJob.objects.create(request=req, requested_by=self.pc)
        self.assertEqual(job.pipeline_outputs_json, {})

    def test_platform_error_stage_wraps(self):
        req = self._sent_to_pc_request()
        c0, c_prev, c_lab, c_lab_prev = self._fake_chunks()

        def boom(*args, **kwargs):
            raise PlatformAIError(
                code=AIErrorCode.AI_INVALID_OUTPUT,
                user_message="bad json",
                admin_message="detail",
                correlation_id="x",
                model="m",
            )

        with patch(
            "apps.course_audit.services.load_upload_corpora",
            return_value=(c0, c_prev, c_lab, c_lab_prev),
        ):
            with self.assertRaises(CourseAuditAIPipelineError):
                execute_course_audit_ai_v2_pipeline(
                    req,
                    self.pc,
                    correlation_id="corr-test",
                    call_json=boom,
                )
