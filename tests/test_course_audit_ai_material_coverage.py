"""Course Audit AI CA-AI-2C — material chunking, topic index, chunk map reduce."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from apps.accounts.models import Committee, CommitteeMembership, Role, StaffProfile
from apps.catalog.models import Course
from apps.cdp_builder.models import CDPDocument
from apps.course_audit.ai_material_coverage import (
    CHUNK_MAP_MISSING_REFS_FALLBACK_LIMITATION,
    build_cdp_topic_index,
    build_chunk_map_messages,
    build_coverage_chunk_index,
    format_evidence_reference,
    normalize_chunk_map_batch_output,
    normalize_evidence_reference,
    parse_handout_unit,
    reduce_chunk_maps_to_evidence_matrix,
)
from apps.course_audit.ai_review_v2_pipeline import (
    CC_CRITERIA,
    PC_CRITERIA,
    execute_course_audit_ai_v2_pipeline,
    merge_course_audit_v2_outputs_to_legacy_result,
)
from apps.course_audit.cdp_row_classification import (
    chunk_map_topic_index,
    is_teaching_content_row,
)
from apps.course_audit.models import CourseAuditRequest
from apps.workflows.models import WorkflowInstance

User = get_user_model()


class ChunkingAndCapsTests(SimpleTestCase):
    def test_long_file_splits_into_multiple_ordered_chunks(self):
        long_text = ("WORD_" * 800) + "TAIL"
        page = {
            "file": "big.pdf",
            "unit": "page 1",
            "heading": "Lecture",
            "text": long_text,
            "captions": [],
            "category": "",
        }
        with override_settings(
            COURSE_AUDIT_AI_CHUNK_CHARS=3000,
            COURSE_AUDIT_AI_CHUNK_OVERLAP_CHARS=400,
            COURSE_AUDIT_AI_MAX_CHUNKS_PER_FILE=20,
            COURSE_AUDIT_AI_MAX_CHUNKS_PER_JOB=50,
            COURSE_AUDIT_AI_CHUNK_BATCH_SIZE=3,
        ):
            chunks, summary = build_coverage_chunk_index(
                theory_current=[page],
                theory_previous=None,
                lab_current=None,
                lab_previous=None,
            )
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[0]["file"], "big.pdf")
        self.assertEqual(chunks[0]["chunk_index"], 0)
        self.assertEqual(chunks[1]["chunk_index"], 1)
        self.assertEqual(summary["total_chunks"], len(chunks))

    def test_max_chunks_per_job_caps_without_error(self):
        text_a = "A" * 5000
        text_b = "B" * 5000
        pages = [
            {"file": "a.pdf", "unit": "page 1", "heading": "", "text": text_a, "captions": [], "category": ""},
            {"file": "b.pdf", "unit": "page 1", "heading": "", "text": text_b, "captions": [], "category": ""},
        ]
        with override_settings(
            COURSE_AUDIT_AI_CHUNK_CHARS=2000,
            COURSE_AUDIT_AI_CHUNK_OVERLAP_CHARS=200,
            COURSE_AUDIT_AI_MAX_CHUNKS_PER_FILE=10,
            COURSE_AUDIT_AI_MAX_CHUNKS_PER_JOB=3,
            COURSE_AUDIT_AI_CHUNK_BATCH_SIZE=2,
        ):
            chunks, summary = build_coverage_chunk_index(
                theory_current=pages,
                theory_previous=None,
                lab_current=None,
                lab_previous=None,
            )
        self.assertLessEqual(len(chunks), 3)
        self.assertGreater(summary.get("total_chunks_excluded_by_job_cap", 0), 0)
        self.assertTrue(any("cap" in (x or "").lower() for x in (summary.get("limitations") or [])))


class CdpTopicIndexTests(SimpleTestCase):
    def test_topic_index_lists_theory_and_practical_rows(self):
        bundle = {
            "weekly": {
                "theory_rows": [
                    {
                        "week": "1",
                        "topic": "Intro",
                        "clos": "CLO1",
                        "gas": "",
                        "methods": "Lecture",
                        "assessment": "Quiz",
                        "hours": "2",
                    }
                ],
                "practical_rows": [
                    {
                        "week": "2",
                        "topic": "Lab 1",
                        "clos": "",
                        "gas": "GA1",
                        "methods": "Lab",
                        "assessment": "Report",
                        "hours": "3",
                    }
                ],
            }
        }
        idx = build_cdp_topic_index(bundle)
        self.assertEqual(idx["schema_version"], "cdp_topic_index_v1")
        self.assertEqual(idx["theory_rows"][0]["row_id"], "theory-1")
        self.assertEqual(idx["practical_rows"][0]["row_id"], "practical-1")
        self.assertEqual(idx["theory_rows"][0]["topic_title"], "Intro")


class ReduceMatrixTests(SimpleTestCase):
    def test_reducer_aggregates_row_evidence(self):
        topic = {
            "schema_version": "cdp_topic_index_v1",
            "theory_rows": [{"row_id": "theory-1", "row_type": "theory", "week": "1", "topic_title": "T"}],
            "practical_rows": [],
        }
        maps = [
            {
                "schema_version": "course_audit_chunk_evidence_map_v1",
                "matched_cdp_rows": [
                    {
                        "row_type": "theory",
                        "row_id": "theory-1",
                        "week_label": "1",
                        "match_strength": "strong",
                        "evidence_summary": "Found in chunk",
                        "missing_or_weak_evidence": "",
                    }
                ],
                "practical_evidence_detected": "no",
                "assessment_evidence_detected": "yes",
                "limitations": [],
            }
        ]
        summary = {"total_chunks": 2, "total_chunks_excluded_by_job_cap": 0, "limitations": []}
        matrix = reduce_chunk_maps_to_evidence_matrix(
            cdp_topic_index=topic,
            chunk_map_outputs=maps,
            chunk_index_summary=summary,
        )
        self.assertEqual(matrix["schema_version"], "material_evidence_matrix_v1")
        self.assertEqual(matrix["theory_rows"][0]["evidence_found"], "yes")
        self.assertEqual(matrix["theory_rows"][0]["matched_chunk_count"], 1)
        cov = matrix["overall_material_coverage"]
        self.assertEqual(cov["total_chunks_considered"], 2)


class ChunkMapBatchingIntegrationTests(TestCase):
    """Pipeline invokes batched chunk-map using call_openai_chat_json (mocked)."""

    @classmethod
    def setUpTestData(cls):
        cls.pc_role = Role.objects.create(key="PROGRAM_COORDINATOR", name="PC")
        cls.lecturer_role = Role.objects.create(key="LECTURER", name="Lecturer")
        cls.committee, _ = Committee.objects.get_or_create(
            name="CC CAMAT",
            scope_level="UNIT",
            branch="MUSCAT",
            unit="EECE",
            department="",
            defaults={"active": True},
        )
        cls.creator = User.objects.create_user("camat_creator", "c@e.com", "pw")
        cls.pc = User.objects.create_user("camat_pc", "p@e.com", "pw")
        StaffProfile.objects.create(
            user=cls.creator, name="C", email="c@e.com", role=cls.lecturer_role, branch="MUSCAT", unit="EECE"
        )
        StaffProfile.objects.create(
            user=cls.pc, name="P", email="p@e.com", role=cls.pc_role, branch="MUSCAT", unit="EECE"
        )
        cls.cc = User.objects.create_user("camat_cc", "cc@e.com", "pw")
        sp = StaffProfile.objects.create(user=cls.cc, name="CC", email="cc@e.com", branch="MUSCAT", unit="EECE")
        CommitteeMembership.objects.create(committee=cls.committee, staff_profile=sp, role="MEMBER")
        cls.course = Course.objects.create(code="EGCO9991", title="CAMAT", unit="EECE", active=True)
        cls.cdp = CDPDocument.objects.create(
            owner=cls.creator,
            course_code=cls.course.code,
            course_title=cls.course.title,
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            data={
                "faculty": [{"name": "C", "email": "c@e.com"}],
                "weekly_theory": [{"week_no": 1, "topic": "Week1", "clos_covered": "CLO1"}],
                "weekly_practical": [{"week_no": 1, "topic": "Lab1"}],
            },
        )

    def test_chunk_map_batches_call_openai(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="COURSE_AUDIT",
            status="IN_PROGRESS",
            context={},
            created_by=self.creator,
        )
        req = CourseAuditRequest.objects.create(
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
        fake_page = {
            "file": "h.pdf",
            "unit": "page 1",
            "heading": "x",
            "text": "course content " * 200,
            "captions": [],
            "category": "",
        }

        def canned(messages, *, purpose, correlation_id=None, model=None, timeout=None):
            if "stage_chunk_map" in purpose:
                return (
                    {
                        "schema_version": "course_audit_chunk_evidence_map_v1",
                        "reviewed_chunks": ["THEORY_CURRENT|h.pdf|0"],
                        "material_topics_detected": [],
                        "matched_cdp_rows": [
                            {
                                "row_type": "theory",
                                "row_id": "theory-1",
                                "week_label": "1",
                                "match_strength": "partial",
                                "evidence_summary": "mention",
                                "missing_or_weak_evidence": "",
                            }
                        ],
                        "practical_evidence_detected": "no",
                        "assessment_evidence_detected": "no",
                        "cdps_topics_not_found_in_this_batch": [],
                        "concerns_for_pc_checklist": [],
                        "concerns_for_cc_checklist": [],
                        "limitations": [],
                    },
                    "gpt-mock",
                )
            if "stage_1_material_overview" in purpose:
                return (
                    {
                        "schema_version": "course_audit_material_overview_v1",
                        "topic_sketch": [],
                        "week_guesses": [],
                        "coverage_notes": [],
                        "limitations": [],
                        "confidence": "medium",
                    },
                    "gpt-mock",
                )
            if "stage_2_cdp_alignment" in purpose:
                return (
                    {
                        "schema_version": "course_audit_cdp_alignment_v1",
                        "theory_rows": [],
                        "practical_rows": [],
                        "clo_ga_alignment": [],
                        "missing_or_weak_evidence": [],
                        "refs": [],
                    },
                    "gpt-mock",
                )
            if "stage_final_review" in purpose:
                from apps.course_audit.ai_final_review import FINAL_REVIEW_SCHEMA

                return (
                    {
                        "schema_version": FINAL_REVIEW_SCHEMA,
                        "overall_summary": "S",
                        "pc_notes": "",
                        "cc_notes": "",
                        "severity": "low",
                        "action_items": [],
                        "pc_review": {
                            k: {"rating": "meet", "evidence": "e", "remarks": "r"} for k in PC_CRITERIA
                        },
                        "cc_review": {
                            k: {"answer": "yes", "evidence": "e", "remarks": "r"} for k in CC_CRITERIA
                        },
                    },
                    "gpt-mock",
                )
            raise AssertionError(purpose)

        openai = MagicMock(side_effect=canned)
        with patch("apps.course_audit.services.load_upload_corpora", return_value=([fake_page], None, None, None)):
            with patch("apps.course_audit.ai_review_v2_pipeline.call_openai_chat_json", openai):
                legacy, bundle, _ = execute_course_audit_ai_v2_pipeline(req, self.pc, correlation_id="x", call_json=None)

        chunk_calls = [c for c in openai.call_args_list if "stage_chunk_map" in str(c.kwargs.get("purpose", ""))]
        self.assertGreaterEqual(len(chunk_calls), 1)
        self.assertIn("material_evidence_matrix", bundle)
        self.assertIn("course_audit_final_review_v2", bundle)
        self.assertEqual(bundle["material_evidence_matrix"]["schema_version"], "material_evidence_matrix_v1")
        matrix = bundle["material_evidence_matrix"]
        self.assertIn("citation_index", matrix)
        self.assertGreater(len((matrix.get("citation_index") or {}).get("evidence_sources") or []), 0)
        self.assertIn("pc_review", legacy)
        self.assertIn("cc_review", legacy)
        self.assertIn("overall_summary", legacy)
        self.assertIn("action_items", legacy)
        self.assertIn("trace", legacy)


class SourceMetadataTests(SimpleTestCase):
    def test_parse_handout_unit_page_and_slide(self):
        p = parse_handout_unit("page 12")
        self.assertEqual(p["page"], 12)
        self.assertTrue(p["page_metadata_available"])
        s = parse_handout_unit("slide 3")
        self.assertEqual(s["slide"], 3)
        self.assertFalse(parse_handout_unit("section A")["page_metadata_available"])

    def test_coverage_chunk_preserves_page_metadata(self):
        pages = [
            {"file": "DBMS_Lab_Manual.pdf", "unit": "page 12", "heading": "SQL", "text": "SELECT " * 50, "captions": [], "category": ""},
            {"file": "DBMS_Lab_Manual.pdf", "unit": "page 13", "heading": "PL/SQL", "text": "PROCEDURE " * 50, "captions": [], "category": ""},
        ]
        with override_settings(
            COURSE_AUDIT_AI_CHUNK_CHARS=8000,
            COURSE_AUDIT_AI_CHUNK_OVERLAP_CHARS=400,
            COURSE_AUDIT_AI_MAX_CHUNKS_PER_FILE=10,
            COURSE_AUDIT_AI_MAX_CHUNKS_PER_JOB=20,
        ):
            chunks, _ = build_coverage_chunk_index(
                theory_current=pages,
                theory_previous=None,
                lab_current=None,
                lab_previous=None,
            )
        self.assertEqual(len(chunks), 1)
        ch = chunks[0]
        self.assertEqual(ch["file_label"], "DBMS_Lab_Manual.pdf")
        self.assertTrue(ch["page_metadata_available"])
        self.assertEqual(ch["page_start"], 12)
        self.assertEqual(ch["page_end"], 13)
        self.assertIn("12", ch.get("page_range") or "")

    def test_chunk_map_prompt_includes_source_metadata(self):
        chunk = {
            "chunk_id": "LAB|x.pdf|0",
            "file": "x.pdf",
            "file_label": "x.pdf",
            "source_type": "practical_lab_handout_current",
            "source_label": "page 4",
            "page_start": 4,
            "page_end": 4,
            "page_range": "4",
            "slide_start": None,
            "slide_end": None,
            "page_metadata_available": True,
            "slide_metadata_available": False,
            "char_count": 100,
            "text_snippet": "snippet",
        }
        msgs = build_chunk_map_messages(cdp_topic_index={"theory_rows": [], "practical_rows": []}, batch_chunks=[chunk], batch_index=0)
        user = msgs[1]["content"]
        self.assertIn("page_metadata_available", user)
        self.assertIn("evidence_references", user)
        self.assertIn("invent page numbers", msgs[0]["content"])

    def test_reducer_preserves_evidence_sources_with_pages(self):
        topic = {
            "schema_version": "cdp_topic_index_v1",
            "theory_rows": [{"row_id": "theory-1", "row_type": "theory", "week": "1", "topic_title": "T"}],
            "practical_rows": [],
        }
        coverage = [
            {
                "chunk_id": "THEORY_CURRENT|handout.pdf|0",
                "file": "handout.pdf",
                "file_label": "handout.pdf",
                "page_start": 4,
                "page_end": 4,
                "page_range": "4",
                "page_metadata_available": True,
                "slide_metadata_available": False,
            }
        ]
        maps = [
            {
                "schema_version": "course_audit_chunk_evidence_map_v1",
                "matched_cdp_rows": [
                    {
                        "row_type": "theory",
                        "row_id": "theory-1",
                        "match_strength": "strong",
                        "evidence_summary": "SQL topic present",
                        "evidence_references": [
                            {
                                "file_label": "handout.pdf",
                                "page": 4,
                                "chunk_id": "THEORY_CURRENT|handout.pdf|0",
                                "evidence_snippet": "SELECT examples",
                                "relevance": "supports week 1",
                            }
                        ],
                    }
                ],
                "limitations": [],
            }
        ]
        matrix = reduce_chunk_maps_to_evidence_matrix(
            cdp_topic_index=topic,
            chunk_map_outputs=maps,
            chunk_index_summary={"total_chunks": 1, "limitations": []},
            coverage_chunks=coverage,
        )
        row = matrix["theory_rows"][0]
        self.assertGreaterEqual(len(row["evidence_sources"]), 1)
        self.assertIn("p. 4", row["source_summary"])
        self.assertIn("citation_index", matrix)

    def test_no_hallucinated_page_when_metadata_absent(self):
        ref = normalize_evidence_reference(
            {"file_label": "notes.txt", "page": 99, "chunk_id": "THEORY_CURRENT|notes.txt|0"},
            chunk_catalog={
                "THEORY_CURRENT|notes.txt|0": {
                    "file_label": "notes.txt",
                    "page_metadata_available": False,
                    "slide_metadata_available": False,
                }
            },
        )
        formatted = format_evidence_reference(ref)
        self.assertNotIn("p. 99", formatted)
        self.assertIn("page metadata not available", formatted.lower())


class CitationFallbackTests(SimpleTestCase):
    def test_chunk_map_missing_refs_gets_fallback_from_reviewed_chunks(self):
        catalog = {
            "THEORY_CURRENT|handout.pptx|0": {
                "chunk_id": "THEORY_CURRENT|handout.pptx|0",
                "file_label": "DBMS_Handout.pptx",
                "slide_start": 12,
                "slide_end": 12,
                "slide_metadata_available": True,
                "page_metadata_available": False,
            }
        }
        batch = {
            "schema_version": "course_audit_chunk_evidence_map_v1",
            "reviewed_chunks": ["THEORY_CURRENT|handout.pptx|0"],
            "matched_cdp_rows": [
                {
                    "row_type": "theory",
                    "row_id": "theory-1",
                    "match_strength": "strong",
                    "evidence_summary": "ER model covered",
                }
            ],
            "limitations": [],
        }
        out = normalize_chunk_map_batch_output(batch, chunk_catalog=catalog)
        refs = out["matched_cdp_rows"][0]["evidence_references"]
        self.assertEqual(len(refs), 1)
        self.assertIn("slide 12", format_evidence_reference(refs[0]))
        self.assertIn(CHUNK_MAP_MISSING_REFS_FALLBACK_LIMITATION, out["limitations"])

    def test_pptx_slide_metadata_formats_slide_n(self):
        catalog = {
            "THEORY_CURRENT|slides.pptx|0": {
                "chunk_id": "THEORY_CURRENT|slides.pptx|0",
                "file_label": "Week4.pptx",
                "slide_start": 18,
                "slide_metadata_available": True,
                "page_metadata_available": False,
            }
        }
        batch = {
            "schema_version": "course_audit_chunk_evidence_map_v1",
            "reviewed_chunks": ["THEORY_CURRENT|slides.pptx|0"],
            "matched_cdp_rows": [
                {
                    "row_id": "theory-4",
                    "row_type": "theory",
                    "match_strength": "partial",
                    "evidence_summary": "networking",
                }
            ],
        }
        out = normalize_chunk_map_batch_output(batch, chunk_catalog=catalog)
        formatted = format_evidence_reference(out["matched_cdp_rows"][0]["evidence_references"][0])
        self.assertIn("Week4.pptx", formatted)
        self.assertIn("slide 18", formatted)

    def test_pdf_page_metadata_formats_p_dot_n(self):
        catalog = {
            "LAB|manual.pdf|0": {
                "chunk_id": "LAB|manual.pdf|0",
                "file_label": "manual.pdf",
                "page_start": 4,
                "page_end": 5,
                "page_metadata_available": True,
                "slide_metadata_available": False,
            }
        }
        batch = {
            "schema_version": "course_audit_chunk_evidence_map_v1",
            "reviewed_chunks": ["LAB|manual.pdf|0"],
            "matched_cdp_rows": [
                {
                    "row_id": "practical-1",
                    "row_type": "practical",
                    "match_strength": "strong",
                    "evidence_summary": "lab SQL",
                }
            ],
        }
        out = normalize_chunk_map_batch_output(batch, chunk_catalog=catalog)
        formatted = format_evidence_reference(out["matched_cdp_rows"][0]["evidence_references"][0])
        self.assertIn("manual.pdf", formatted)
        self.assertIn("pp. 4-5", formatted)

    def test_reducer_citation_index_nonempty_after_fallback(self):
        topic = {
            "schema_version": "cdp_topic_index_v1",
            "theory_rows": [{"row_id": "theory-1", "row_type": "theory", "week": "1", "topic_title": "T"}],
            "practical_rows": [],
        }
        coverage = [
            {
                "chunk_id": "THEORY_CURRENT|x.pdf|0",
                "file_label": "x.pdf",
                "page_start": 2,
                "page_end": 2,
                "page_metadata_available": True,
                "slide_metadata_available": False,
            }
        ]
        maps = [
            normalize_chunk_map_batch_output(
                {
                    "schema_version": "course_audit_chunk_evidence_map_v1",
                    "reviewed_chunks": ["THEORY_CURRENT|x.pdf|0"],
                    "matched_cdp_rows": [
                        {
                            "row_type": "theory",
                            "row_id": "theory-1",
                            "match_strength": "strong",
                            "evidence_summary": "topic present",
                        }
                    ],
                },
                chunk_catalog={coverage[0]["chunk_id"]: coverage[0]},
            )
        ]
        matrix = reduce_chunk_maps_to_evidence_matrix(
            cdp_topic_index=topic,
            chunk_map_outputs=maps,
            chunk_index_summary={"total_chunks": 1, "limitations": []},
            coverage_chunks=coverage,
        )
        self.assertIn("citation_index", matrix)
        self.assertGreater(len(matrix["citation_index"]["evidence_sources"]), 0)
        self.assertNotIn("Sources checked:", matrix["theory_rows"][0]["source_summary"])
        self.assertIn("x.pdf", matrix["theory_rows"][0]["source_summary"])


class CdpTeachingRowClassificationTests(SimpleTestCase):
    """CA-AI-2F — teaching vs assessment/admin weekly rows."""

    def _mixed_weekly_bundle(self) -> dict:
        return {
            "weekly": {
                "theory_rows": [
                    {
                        "week": "5",
                        "topic": "Normalization",
                        "clos": "CLO2",
                        "gas": "",
                        "methods": "Lecture",
                        "assessment": "",
                        "hours": "2",
                    },
                    {
                        "week": "8",
                        "topic": "MID SEM EXAM",
                        "clos": "",
                        "gas": "",
                        "methods": "",
                        "assessment": "Exam",
                        "hours": "2",
                    },
                    {
                        "week": "10",
                        "topic": "Test",
                        "clos": "",
                        "gas": "",
                        "methods": "",
                        "assessment": "Test",
                        "hours": "1",
                    },
                    {
                        "week": "12",
                        "topic": "Assignment submission",
                        "clos": "",
                        "gas": "",
                        "methods": "",
                        "assessment": "Assignment",
                        "hours": "0",
                    },
                    {
                        "week": "16",
                        "topic": "Final Exam",
                        "clos": "",
                        "gas": "",
                        "methods": "",
                        "assessment": "Exam",
                        "hours": "3",
                    },
                ],
                "practical_rows": [],
            }
        }

    def test_only_normalization_classified_as_teaching_content(self):
        idx = build_cdp_topic_index(self._mixed_weekly_bundle())
        teaching = [r for r in idx["theory_rows"] if r.get("is_teaching_content")]
        schedule = idx.get("schedule_context_rows") or []
        self.assertEqual(len(teaching), 1)
        self.assertEqual(teaching[0]["topic_title"], "Normalization")
        self.assertEqual(len(schedule), 4)
        titles = {r["topic_title"] for r in schedule}
        self.assertEqual(
            titles,
            {"MID SEM EXAM", "Test", "Assignment submission", "Final Exam"},
        )
        map_idx = chunk_map_topic_index(idx)
        self.assertEqual(len(map_idx["theory_rows"]), 1)
        self.assertEqual(map_idx["theory_rows"][0]["topic_title"], "Normalization")
        self.assertEqual(len(map_idx["schedule_context_rows"]), 4)

    def test_is_teaching_content_row_helper(self):
        self.assertTrue(
            is_teaching_content_row({"topic_title": "ER modelling", "teaching_methods": "Lecture"})
        )
        self.assertFalse(is_teaching_content_row({"topic_title": "MID SEM EXAM"}))
        self.assertFalse(is_teaching_content_row({"topic_title": "Final Exam"}))
        self.assertFalse(is_teaching_content_row({"topic_title": "Assignment submission"}))

    def test_reduce_weak_or_missing_excludes_assessment_rows(self):
        bundle = self._mixed_weekly_bundle()
        idx = build_cdp_topic_index(bundle)
        maps = [
            {
                "schema_version": "course_audit_chunk_evidence_map_v1",
                "reviewed_chunks": [],
                "matched_cdp_rows": [
                    {
                        "row_type": "theory",
                        "row_id": "theory-1",
                        "match_strength": "none",
                        "missing_or_weak_evidence": "no slides for normalization",
                    },
                    {
                        "row_type": "theory",
                        "row_id": "theory-2",
                        "match_strength": "none",
                        "missing_or_weak_evidence": "no slides for mid sem exam",
                    },
                    {
                        "row_type": "theory",
                        "row_id": "theory-3",
                        "match_strength": "none",
                        "missing_or_weak_evidence": "no slides for test",
                    },
                    {
                        "row_type": "theory",
                        "row_id": "theory-4",
                        "match_strength": "none",
                        "missing_or_weak_evidence": "no slides for assignment",
                    },
                    {
                        "row_type": "theory",
                        "row_id": "theory-5",
                        "match_strength": "none",
                        "missing_or_weak_evidence": "no slides for final exam",
                    },
                ],
            }
        ]
        matrix = reduce_chunk_maps_to_evidence_matrix(
            cdp_topic_index=idx,
            chunk_map_outputs=maps,
            chunk_index_summary={"total_chunks": 0, "limitations": []},
        )
        weak = (matrix.get("overall_material_coverage") or {}).get("weak_or_missing_rows") or []
        weak_text = " ".join(weak).lower()
        self.assertIn("normalization", weak_text)
        self.assertNotIn("mid sem exam", weak_text)
        self.assertNotIn("final exam", weak_text)
        self.assertNotIn("assignment submission", weak_text)
        self.assertEqual(len(matrix.get("theory_rows") or []), 1)
        self.assertEqual(len(matrix.get("schedule_context_rows") or []), 4)

    def test_merge_final_review_excludes_mechanical_labels_and_schedule_gaps(self):
        from apps.course_audit.ai_final_review import FINAL_REVIEW_SCHEMA

        pc = {
            crit: {"rating": "meet", "remarks": "", "evidence": "ok"}
            for crit in PC_CRITERIA
        }
        pc["coverage_vs_outcomes"] = {
            "rating": "below",
            "evidence": (
                "Slides cover ER modelling but practical SQL is thin. "
                "Gaps: missing PL/SQL\nSources checked: handout.pdf p. 2"
            ),
            "remarks": "Suggested actions: add labs",
        }
        bundle = {
            "material_inventory": {"corpus_stats": {"lecture_previous_chunks": 1}},
            "course_audit_final_review_v2": {
                "schema_version": FINAL_REVIEW_SCHEMA,
                "overall_summary": "S",
                "pc_notes": "",
                "cc_notes": "",
                "severity": "low",
                "action_items": [],
                "pc_review": pc,
                "cc_review": {
                    k: {"answer": "yes", "evidence": "ok", "remarks": ""} for k in CC_CRITERIA
                },
            },
        }
        legacy = merge_course_audit_v2_outputs_to_legacy_result(bundle)
        cov = next(r for r in legacy["pc_review"] if r["criterion"] == "coverage_vs_outcomes")
        combined = (cov["evidence"] + " " + cov["remarks"]).lower()
        self.assertNotIn("gaps:", combined)
        self.assertNotIn("sources checked:", combined)
        self.assertNotIn("suggested actions:", combined)
        self.assertIn("er modelling", combined)
