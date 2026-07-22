"""CA-AI-2G / CA-AI-2H — final reviewer output, prompt hardening, and merge mapping."""

from __future__ import annotations

from django.test import SimpleTestCase

from apps.course_audit.ai_final_review import (
    FINAL_REVIEW_SCHEMA,
    FINAL_REVIEW_SOURCE_BOUND_RULES,
    FORBIDDEN_OUTPUT_SUBSTRINGS,
    build_final_review_evidence_packet,
    build_final_review_messages,
    evidence_has_bare_slide_citation,
    validate_and_normalize_final_review,
)
from apps.course_audit.ai_review_v2_pipeline import (
    CC_CRITERIA,
    PC_CRITERIA,
    merge_course_audit_v2_outputs_to_legacy_result,
)


def _sample_final_review(
    pc_patch: dict | None = None,
    cc_patch: dict | None = None,
) -> dict:
    pc = {
        crit: {
            "rating": "meet",
            "remarks": f"Remarks for {crit}.",
            "evidence": f"Evidence for {crit}.",
        }
        for crit in PC_CRITERIA
    }
    cc = {
        crit: {
            "answer": "yes",
            "remarks": f"CC remarks for {crit}.",
            "evidence": f"CC evidence for {crit}.",
        }
        for crit in CC_CRITERIA
    }
    if pc_patch:
        pc.update(pc_patch)
    if cc_patch:
        cc.update(cc_patch)
    return {
        "schema_version": FINAL_REVIEW_SCHEMA,
        "overall_summary": "Materials are broadly aligned with the approved CDP.",
        "pc_notes": "PC should confirm lab coverage.",
        "cc_notes": "CC should review reference slides.",
        "severity": "medium",
        "action_items": ["Add module-level outcomes to chapter 3."],
        "pc_review": pc,
        "cc_review": cc,
    }


class FinalReviewValidationTests(SimpleTestCase):
    def test_forbidden_mechanical_labels_stripped(self):
        raw = _sample_final_review()
        raw["pc_review"]["coverage_vs_outcomes"] = {
            "rating": "below",
            "remarks": "Risks: confusion\nSuggested actions: add labs",
            "evidence": "Weak support.\nGaps: SQL\nEvidence strength: partial\nSources checked: a.pdf p. 1",
        }
        norm = validate_and_normalize_final_review(raw, has_previous_materials=False)
        combined = (
            norm["pc_review"]["coverage_vs_outcomes"]["evidence"]
            + norm["pc_review"]["coverage_vs_outcomes"]["remarks"]
        ).lower()
        for forbidden in FORBIDDEN_OUTPUT_SUBSTRINGS:
            assert forbidden not in combined, forbidden
        assert "weak support" in combined

    def test_coverage_does_not_keep_schedule_event_missing_wording(self):
        raw = _sample_final_review()
        raw["pc_review"]["coverage_vs_outcomes"] = {
            "rating": "below",
            "remarks": "",
            "evidence": "Missing handout for MID SEM EXAM and Final Exam weeks.",
        }
        norm = validate_and_normalize_final_review(raw, has_previous_materials=True)
        ev = norm["pc_review"]["coverage_vs_outcomes"]["evidence"].lower()
        assert "mid sem exam" not in ev
        assert "final exam" not in ev

    def test_updated_vs_previous_not_applicable_without_previous_materials(self):
        raw = _sample_final_review()
        raw["pc_review"]["updated_vs_previous"] = {
            "rating": "meet",
            "remarks": "",
            "evidence": "Current slides (Handouts_DBMS.pptx slide 11) show updates.",
        }
        norm = validate_and_normalize_final_review(raw, has_previous_materials=False)
        row = norm["pc_review"]["updated_vs_previous"]
        assert row["rating"] == "not_applicable"
        assert "slide 11" not in row["evidence"].lower()
        assert "previous" in row["evidence"].lower()

    def test_max_three_inline_citations_per_criterion(self):
        raw = _sample_final_review()
        raw["pc_review"]["coverage_vs_outcomes"] = {
            "rating": "meet",
            "remarks": "",
            "evidence": (
                "Topics covered (A.pdf slide 1; B.pdf slide 2; C.pdf slide 3; "
                "D.pdf slide 4; E.pdf slide 5)."
            ),
        }
        norm = validate_and_normalize_final_review(raw, has_previous_materials=True)
        import re

        cites = re.findall(r"\.(?:pdf|pptx)\b", norm["pc_review"]["coverage_vs_outcomes"]["evidence"], re.I)
        assert len(cites) <= 3

    def test_outcomes_per_chapter_evidence_distinct_from_coverage(self):
        raw = _sample_final_review()
        raw["pc_review"]["coverage_vs_outcomes"]["evidence"] = (
            "CLO-level coverage is visible (Handouts_DBMS.pptx slides 11–14)."
        )
        raw["cc_review"]["outcomes_per_chapter"] = {
            "answer": "no",
            "remarks": "Chapter 4 lacks module outcomes.",
            "evidence": "Only global CLOs appear on slide 2; chapter 4 has no stated outcomes.",
        }
        norm = validate_and_normalize_final_review(raw, has_previous_materials=True)
        cov = norm["pc_review"]["coverage_vs_outcomes"]["evidence"]
        opc = norm["cc_review"]["outcomes_per_chapter"]["evidence"]
        assert cov != opc
        assert "chapter 4" in opc.lower()

    def test_template_utilized_guidance_in_final_prompt(self):
        messages = build_final_review_messages(
            cdp_snapshot={"course_code": "X", "course_title": "T"},
            cdp_topic_index={"theory_rows": [], "practical_rows": []},
            inventory={"corpus_stats": {}},
            stage_context={},
            overview={},
            alignment={},
            source_excerpts=[],
            material_evidence_matrix={},
            has_previous_materials=False,
        )
        system = messages[0]["content"]
        self.assertIn("Consistent slide design alone is not sufficient", system)
        self.assertIn("Global CLOs in the CDP alone are not sufficient", system)


class FinalReviewPromptHardeningTests(SimpleTestCase):
    """CA-AI-2H — strict source-bound final reviewer contract."""

    def _messages(self):
        matrix = {
            "theory_rows": [
                {
                    "week": "5",
                    "topic_title": "Normalization",
                    "row_type": "theory",
                    "evidence_found": "partial",
                    "evidence_summary": "Normalization discussed",
                    "source_summary": "Handouts_DBMS.pptx slide 26",
                    "evidence_sources": [
                        {
                            "file_label": "Handouts_DBMS.pptx",
                            "slide": 26,
                            "slide_metadata_available": True,
                            "chunk_id": "T|h|0",
                            "evidence_snippet": "3NF steps",
                        }
                    ],
                }
            ],
            "practical_rows": [],
            "schedule_context_rows": [{"topic_title": "MID SEM EXAM"}],
            "citation_index": {"evidence_sources": []},
            "overall_material_coverage": {"weak_or_missing_rows": []},
        }
        return build_final_review_messages(
            cdp_snapshot={"course_code": "EGCO3120", "clos": "CLO1: DB design"},
            cdp_topic_index={"theory_rows": [], "practical_rows": []},
            inventory={"corpus_stats": {}},
            stage_context={"coverage_semantics": {}},
            overview={},
            alignment={},
            source_excerpts=[{"source_label": "Handouts_DBMS.pptx slide 11", "preview": "DBMS intro"}],
            material_evidence_matrix=matrix,
            has_previous_materials=False,
        )

    def test_prompt_contains_source_bound_and_cdp_material_rules(self):
        system = self._messages()[0]["content"]
        self.assertIn(FINAL_REVIEW_SOURCE_BOUND_RULES, system)
        self.assertIn("file name or shortened file label", system)
        self.assertIn("CDP states", system)
        self.assertIn("uploaded materials do not show sufficient supporting evidence", system)
        self.assertIn("Never cite bare 'slides 11, 3'", system)

    def test_prompt_coverage_and_innovative_methods_definitions(self):
        system = self._messages()[0]["content"]
        self.assertIn("Mid Exam", system)
        self.assertIn("Final Exam", system)
        self.assertIn("Do not rate Meet because the CDP weekly plan mentions Kahoot", system)
        self.assertIn("uploaded teaching materials only", system.lower())

    def test_user_payload_includes_source_evidence_packet(self):
        user = self._messages()[1]["content"]
        self.assertIn("source_evidence_packet", user)
        self.assertIn("matrix_teaching_row_evidence", user)
        self.assertIn("Handouts_DBMS.pptx", user)

    def test_evidence_packet_labels_cdp_rows_as_expectations_only(self):
        packet = build_final_review_evidence_packet(
            material_evidence_matrix={
                "theory_rows": [
                    {
                        "topic_title": "SQL",
                        "evidence_sources": [
                            {
                                "file_label": "Lab.pdf",
                                "page": 2,
                                "page_metadata_available": True,
                                "chunk_id": "L|x|0",
                            }
                        ],
                    }
                ],
                "practical_rows": [],
                "citation_index": {"evidence_sources": []},
            },
            cdp_snapshot={"clos": "CLO1"},
            cdp_topic_index={"theory_rows": [], "practical_rows": []},
            source_excerpts=[],
            stage_context={},
        )
        self.assertIn("CDP expectations", packet["usage"])
        self.assertEqual(packet["matrix_teaching_row_evidence"][0]["topic"], "SQL")
        self.assertIn("Lab.pdf", packet["matrix_teaching_row_evidence"][0]["formatted_source_citations"][0])


class FinalReviewSanitizerTests(SimpleTestCase):
    def test_bare_slide_parenthetical_removed_without_filename(self):
        raw = _sample_final_review()
        raw["pc_review"]["coverage_vs_outcomes"]["evidence"] = (
            "Slides discuss database concepts (slides 11, 3)."
        )
        norm = validate_and_normalize_final_review(raw, has_previous_materials=True)
        ev = norm["pc_review"]["coverage_vs_outcomes"]["evidence"]
        self.assertFalse(evidence_has_bare_slide_citation(ev))
        self.assertNotIn("slides 11", ev.lower())

    def test_weekly_topics_relabeled_to_cdp_weekly_plan(self):
        raw = _sample_final_review()
        raw["pc_review"]["innovative_methods"] = {
            "rating": "meet",
            "remarks": "",
            "evidence": "Weekly topics show Kahoot activities.",
        }
        norm = validate_and_normalize_final_review(raw, has_previous_materials=True)
        ev = norm["pc_review"]["innovative_methods"]["evidence"].lower()
        self.assertIn("cdp weekly plan", ev)
        self.assertNotIn("weekly topics", ev)

    def test_merge_preserves_model_inline_citations(self):
        final = _sample_final_review()
        cited = (
            "Handouts_DBMS_DemoFaculty_Sem2_2025-26.pptx, slide 11 introduces DBMS; slide 26 normalization."
        )
        final["pc_review"]["coverage_vs_outcomes"]["evidence"] = cited
        bundle = {
            "course_audit_final_review_v2": final,
            "material_inventory": {"corpus_stats": {"lecture_previous_chunks": 1}},
        }
        legacy = merge_course_audit_v2_outputs_to_legacy_result(bundle)
        cov = next(r for r in legacy["pc_review"] if r["criterion"] == "coverage_vs_outcomes")
        self.assertEqual(cov["evidence"], cited)
        self.assertIn("slide 11", cov["evidence"])


class FinalReviewMergeTests(SimpleTestCase):
    def test_merge_maps_final_review_without_global_citation_append(self):
        final = _sample_final_review()
        final["pc_review"]["coverage_vs_outcomes"] = {
            "rating": "meet",
            "remarks": "Good CLO alignment.",
            "evidence": "ER modelling is covered in Handouts_DBMS.pptx slide 11.",
        }
        bundle = {
            "course_audit_final_review_v2": final,
            "material_inventory": {"corpus_stats": {"lecture_previous_chunks": 0}},
            "material_evidence_matrix": {
                "citation_index": {
                    "evidence_sources": [
                        {
                            "file_label": "Other.pdf",
                            "slide": 99,
                            "slide_metadata_available": True,
                            "chunk_id": "X|Other.pdf|0",
                        }
                    ],
                    "sources_checked_line": "Other.pdf slide 99",
                },
            },
        }
        legacy = merge_course_audit_v2_outputs_to_legacy_result(bundle)
        cov = next(r for r in legacy["pc_review"] if r["criterion"] == "coverage_vs_outcomes")
        assert cov["evidence"] == final["pc_review"]["coverage_vs_outcomes"]["evidence"]
        assert "Other.pdf" not in cov["evidence"]
        assert "Sources checked:" not in cov["evidence"].lower()

    def test_merge_preserves_all_pc_cc_keys(self):
        final = validate_and_normalize_final_review(
            _sample_final_review(), has_previous_materials=False
        )
        bundle = {
            "course_audit_final_review_v2": final,
            "material_inventory": {"corpus_stats": {}},
        }
        legacy = merge_course_audit_v2_outputs_to_legacy_result(bundle)
        assert [r["criterion"] for r in legacy["pc_review"]] == list(PC_CRITERIA)
        assert [r["criterion"] for r in legacy["cc_review"]] == list(CC_CRITERIA)
        assert legacy["overall_summary"]
        assert legacy["action_items"]

    def test_merge_does_not_copy_matrix_citations_to_unrelated_criteria(self):
        final = _sample_final_review()
        final["pc_review"]["coverage_vs_outcomes"]["evidence"] = (
            "CLO coverage is visible (Handouts_DBMS.pptx slides 11–14)."
        )
        final["pc_review"]["logical_sequence"]["evidence"] = (
            "Topics progress from introduction to advanced SQL without citation clutter."
        )
        bundle = {
            "course_audit_final_review_v2": final,
            "material_inventory": {"corpus_stats": {"lecture_previous_chunks": 1}},
            "material_evidence_matrix": {
                "citation_index": {
                    "evidence_sources": [
                        {
                            "file_label": "Handouts_DBMS.pptx",
                            "slide": 99,
                            "slide_metadata_available": True,
                            "chunk_id": "THEORY|x|0",
                        }
                    ],
                },
            },
        }
        legacy = merge_course_audit_v2_outputs_to_legacy_result(bundle)
        cov = next(r for r in legacy["pc_review"] if r["criterion"] == "coverage_vs_outcomes")
        seq = next(r for r in legacy["pc_review"] if r["criterion"] == "logical_sequence")
        self.assertIn("slides 11", cov["evidence"])
        self.assertNotIn("slide 99", seq["evidence"])
        self.assertNotEqual(cov["evidence"], seq["evidence"])
