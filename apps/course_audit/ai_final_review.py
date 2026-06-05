"""
Course Audit AI — final reviewer output (CA-AI-2G / CA-AI-2H).

The final model call writes staff-facing PC/CC checklist prose directly.
Deterministic code validates and sanitizes only — it does not author remarks.
"""

from __future__ import annotations

import json
import re
from typing import Any

FINAL_REVIEW_SCHEMA = "course_audit_final_review_v2"

FORBIDDEN_OUTPUT_SUBSTRINGS: tuple[str, ...] = (
    "gaps:",
    "risks:",
    "suggested actions:",
    "evidence strength:",
    "sources checked:",
    "theory row theory-",
    "practical row practical-",
)

PC_RATINGS = frozenset({"meet", "below", "above", "not_applicable"})
CC_ANSWERS = frozenset({"yes", "no", "partial", "not_applicable"})
SEVERITY_VALUES = frozenset({"low", "medium", "high"})

MAX_INLINE_CITATIONS_PER_CRITERION = 3

_CITATION_CLAUSE_RE = re.compile(
    r"[^.()]*?\.(?:pdf|pptx|ppt|docx)[^.()]*?"
    r"(?:\(\s*)?(?:slides?\s+\d+(?:\s*[–—-]\s*\d+)?|\bpp?\.?\s*\d+(?:\s*[–—-]\s*\d+)?)",
    re.IGNORECASE,
)
_RAW_CHUNK_ID_RE = re.compile(
    r"\b(?:THEORY|LAB)_(?:CURRENT|PREVIOUS)\|[^\s,;)]+",
    re.IGNORECASE,
)
_MECHANICAL_LINE_RE = re.compile(
    r"(?i)^\s*(Gaps|Risks|Suggested actions|Evidence strength|Sources checked)\s*:"
)
_MATERIAL_CITE_RE = re.compile(r"\.(?:pdf|pptx|ppt|docx)\b", re.IGNORECASE)
_BARE_SLIDES_RE = re.compile(
    r"(?<![\w./])(?:slides?|pp?\.)\s*\d",
    re.IGNORECASE,
)
_WEEKLY_TOPICS_AS_EVIDENCE_RE = re.compile(r"(?i)\bweekly topics\b")
_CDP_MENTION_RE = re.compile(r"(?i)\bcdp\b")
_SCHEDULE_EVENT_TERMS = (
    "mid sem exam",
    "midterm",
    "final exam",
    "assignment submission",
    "submission of assignment",
)

PC_CRITERION_GUIDANCE: dict[str, str] = {
    "coverage_vs_outcomes": (
        "Compare approved CDP CLOs and expected teachable course content against uploaded teaching "
        "materials only. Use CDP weekly teaching rows as expectation context — not as proof of "
        "uploaded coverage. Ignore assessment/schedule rows (Mid Exam, Test, Assignment submission, "
        "Final Exam, revision, holiday, administrative weeks) when judging missing content. Rating "
        "must reflect whether actual uploaded files support CLOs and main teachable topics."
    ),
    "updated_vs_previous": (
        "Compare current uploaded files against previous uploaded files only. If no previous "
        "material was provided, rating must be not_applicable and remarks must state that. Do not "
        "cite current-file slides/pages for this criterion when previous material is absent."
    ),
    "innovative_methods": (
        "Judge innovative delivery using uploaded materials (or clearly documented material tasks). "
        "Accept case-based learning, simulation, project tasks, reflective tasks, flipped prep, "
        "interactive/digital activities, industry examples, Kahoot-style activities only when shown "
        "in uploaded files. Do not rate Meet because the CDP weekly plan mentions Kahoot/case study "
        "unless uploaded materials support it. If only planned in CDP, write: 'CDP states …, but "
        "uploaded materials do not show sufficient supporting evidence.'"
    ),
    "logical_sequence": (
        "Judge whether uploaded materials progress in a logical teaching sequence. Cite actual "
        "file + slide/page progression from sources. Ignore exam/submission weeks except as breaks."
    ),
}

CC_CRITERION_GUIDANCE: dict[str, str] = {
    "template_utilized": (
        "Base judgment on uploaded files. Look for official/expected handout template markers "
        "(headers, footers, course code, version, semester, author/unit/program identifiers, "
        "standardized structure). Consistent slide design alone is not sufficient — cite the file "
        "and slide/page where markers appear or are missing."
    ),
    "outcomes_per_chapter": (
        "Base judgment on uploaded chapter/module/unit pages or slides. Each chapter/module should "
        "have its own outcomes/objectives inside the materials. Global CLOs in the CDP alone are "
        "not sufficient — say so if only CDP lists CLOs."
    ),
    "numbering_structure": (
        "Check section/chapter/slide numbering and consistent hierarchy."
    ),
    "linguistic_clarity": (
        "Check clarity, grammar, readability, and ambiguity in the materials."
    ),
    "organization": (
        "Check module grouping, flow, headings, and navigability."
    ),
    "captions_present": (
        "Check whether figures, tables, diagrams, or images have captions, labels, or explanatory "
        "titles. Cite visual-heavy slides/pages when possible."
    ),
    "proper_citation": (
        "Check whether sources are cited inside uploaded materials. Cite reference/bibliography "
        "slides or pages — not general topic slides."
    ),
    "relevant_references": (
        "Check whether references cited in uploaded materials are relevant and suitable. Cite the "
        "reference/bibliography file location observed."
    ),
}

FINAL_REVIEW_SOURCE_BOUND_RULES = (
    "SOURCE-BOUND EVIDENCE (mandatory when sources exist):\n"
    "- Every criterion evidence field must ground claims in uploaded files when the evidence packet "
    "lists sources.\n"
    "- Each evidence statement should include: file name or shortened file label; page or slide "
    "number when metadata exists; a short observed fact from that location.\n"
    "- Good: 'Handouts_DBMS.pptx, slide 11 introduces DBMS advantages; slide 26 discusses "
    "normalization.'\n"
    "- Bad: 'Slides discuss database concepts.' Bad: 'Materials are generally clear.' Bad: "
    "'Weekly topics show Kahoot.'\n"
    "- Never cite bare 'slides 11, 3' without a file label in the same sentence.\n\n"
    "CDP VS UPLOADED MATERIAL (mandatory):\n"
    "- CDP rows describe planned delivery — not uploaded proof.\n"
    "- If something appears only in the CDP/weekly plan but not in uploaded materials, write: "
    "'CDP states …, but uploaded materials do not show sufficient supporting evidence.'\n"
    "- Do not treat CDP weekly-plan text as uploaded-material evidence.\n"
    "- Do not write 'weekly topics show …' as material proof; say 'CDP weekly plan states …' "
    "when referring to the CDP.\n\n"
    "RATING DISCIPLINE:\n"
    "- Do not use Meet/Yes when evidence is partial, inferred, or only in the CDP.\n"
    "- Use Below/No when important uploaded-material evidence is missing.\n"
    "- Use partial (CC) when some uploaded evidence exists but is insufficient.\n"
    "- Use not_applicable only when the criterion cannot be evaluated (e.g. no previous upload).\n\n"
    "NO GENERIC PROSE:\n"
    "- Remarks: concise and specific. Evidence: must prove the rating.\n"
    "- Avoid 'materials generally', 'it appears', 'seems', 'various topics' unless followed by "
    "concrete cited observations from named files."
)


def inventory_has_previous_materials(inventory: dict[str, Any] | None) -> bool:
    stats = (inventory or {}).get("corpus_stats") or {}
    return bool(stats.get("lecture_previous_chunks") or stats.get("lab_previous_chunks"))


def build_selected_source_excerpts(
    coverage_chunks: list[dict[str, Any]] | None,
    material_evidence_matrix: dict[str, Any] | None,
    *,
    max_excerpts: int = 24,
    preview_chars: int = 280,
) -> list[dict[str, Any]]:
    """Compact labeled excerpts for the final reviewer (prioritize matrix-cited chunks)."""
    matrix = material_evidence_matrix or {}
    by_id = {str(c.get("chunk_id")): c for c in (coverage_chunks or []) if c.get("chunk_id")}
    ordered_ids: list[str] = []
    seen: set[str] = set()

    def add_id(cid: str) -> None:
        if cid and cid not in seen and cid in by_id:
            seen.add(cid)
            ordered_ids.append(cid)

    for row in (matrix.get("theory_rows") or []) + (matrix.get("practical_rows") or []):
        for ref in row.get("evidence_sources") or []:
            if isinstance(ref, dict):
                add_id(str(ref.get("chunk_id") or ""))

    cite_idx = matrix.get("citation_index") or {}
    for ref in cite_idx.get("evidence_sources") or []:
        if isinstance(ref, dict):
            add_id(str(ref.get("chunk_id") or ""))

    for ch in coverage_chunks or []:
        add_id(str(ch.get("chunk_id") or ""))
        if len(ordered_ids) >= max_excerpts:
            break

    excerpts: list[dict[str, Any]] = []
    for cid in ordered_ids[:max_excerpts]:
        ch = by_id[cid]
        label_parts = [str(ch.get("file_label") or ch.get("file") or "").split("/")[-1]]
        if ch.get("page_start") is not None:
            pe = ch.get("page_end")
            ps = ch.get("page_start")
            label_parts.append(f"p. {ps}" if pe in (None, ps) else f"pp. {ps}-{pe}")
        elif ch.get("slide_start") is not None:
            se = ch.get("slide_end")
            ss = ch.get("slide_start")
            label_parts.append(f"slide {ss}" if se in (None, ss) else f"slides {ss}-{se}")
        excerpts.append(
            {
                "chunk_id": cid,
                "source_label": " ".join(p for p in label_parts if p),
                "source_type": ch.get("source_type"),
                "preview": (str(ch.get("text_snippet") or "")[:preview_chars]).strip(),
            }
        )
    return excerpts


def build_final_review_evidence_packet(
    *,
    material_evidence_matrix: dict[str, Any] | None,
    cdp_snapshot: dict[str, Any],
    cdp_topic_index: dict[str, Any],
    source_excerpts: list[dict[str, Any]],
    stage_context: dict[str, Any],
) -> dict[str, Any]:
    """
    Compact, source-labelled evidence for the final reviewer (not raw handouts).

    Matrix rows and excerpts are uploaded-material signals; CDP rows are expectations only.
    """
    from .ai_material_coverage import format_evidence_reference
    from .cdp_row_classification import chunk_map_topic_index, teaching_rows

    matrix = material_evidence_matrix or {}
    teaching_index = chunk_map_topic_index(cdp_topic_index or {})
    row_evidence: list[dict[str, Any]] = []

    for row in (matrix.get("theory_rows") or []) + (matrix.get("practical_rows") or []):
        if not isinstance(row, dict):
            continue
        formatted_refs: list[str] = []
        for ref in row.get("evidence_sources") or []:
            if isinstance(ref, dict):
                line = format_evidence_reference(ref)
                if line:
                    formatted_refs.append(line)
        row_evidence.append(
            {
                "week": row.get("week"),
                "topic": row.get("topic_title"),
                "row_type": row.get("row_type"),
                "evidence_found": row.get("evidence_found"),
                "evidence_summary": (row.get("evidence_summary") or "")[:400],
                "source_summary": row.get("source_summary"),
                "formatted_source_citations": formatted_refs[:5],
            }
        )

    cite_idx = matrix.get("citation_index") or {}
    index_citations: list[str] = []
    for ref in cite_idx.get("evidence_sources") or []:
        if isinstance(ref, dict):
            line = format_evidence_reference(ref)
            if line:
                index_citations.append(line)

    cov = matrix.get("overall_material_coverage") or {}
    matrix_ctx = (stage_context or {}).get("material_evidence_matrix") or {}

    return {
        "usage": (
            "Use matrix_teaching_row_evidence, citation_index_citations, and source_excerpts as "
            "uploaded-material evidence. teaching_content_cdp_rows and schedule_context_rows are "
            "CDP expectations/context only — never cite them as if they were uploaded files."
        ),
        "matrix_teaching_row_evidence": row_evidence[:40],
        "citation_index_citations": index_citations[:12],
        "weak_or_missing_material_rows": (cov.get("weak_or_missing_rows") or [])[:15],
        "assessment_support_signals": matrix.get("assessment_support"),
        "coverage_limitations": (matrix.get("limitations") or matrix_ctx.get("limitations") or [])[:12],
        "schedule_context_rows_cdp_only": [
            {
                "week": r.get("week"),
                "topic": r.get("topic_title"),
                "note": "Schedule/assessment week — not a missing handout topic for coverage_vs_outcomes.",
            }
            for r in (matrix.get("schedule_context_rows") or [])[:20]
            if isinstance(r, dict)
        ],
        "teaching_content_cdp_rows": {
            "theory": teaching_rows(teaching_index.get("theory_rows") or [])[:25],
            "practical": teaching_rows(teaching_index.get("practical_rows") or [])[:25],
        },
        "cdp_clos": (cdp_snapshot.get("clos") or "")[:3500],
        "cdp_goals": (cdp_snapshot.get("goals") or "")[:2000],
        "source_excerpts": source_excerpts[:24],
        "coverage_semantics": (stage_context or {}).get("coverage_semantics"),
    }


def evidence_has_bare_slide_citation(text: str) -> bool:
    """True when slide/page numbers appear without a file label in the same text."""
    if not text or _MATERIAL_CITE_RE.search(text):
        return False
    return bool(_BARE_SLIDES_RE.search(text))


def _pc_criteria() -> tuple[str, ...]:
    from .ai_review_v2_pipeline import PC_CRITERIA

    return PC_CRITERIA


def _cc_criteria() -> tuple[str, ...]:
    from .ai_review_v2_pipeline import CC_CRITERIA

    return CC_CRITERIA


def build_final_review_messages(
    *,
    cdp_snapshot: dict[str, Any],
    cdp_topic_index: dict[str, Any],
    inventory: dict[str, Any],
    stage_context: dict[str, Any],
    overview: dict[str, Any],
    alignment: dict[str, Any],
    source_excerpts: list[dict[str, Any]],
    material_evidence_matrix: dict[str, Any] | None,
    has_previous_materials: bool,
) -> list[dict[str, str]]:
    evidence_packet = build_final_review_evidence_packet(
        material_evidence_matrix=material_evidence_matrix,
        cdp_snapshot=cdp_snapshot,
        cdp_topic_index=cdp_topic_index,
        source_excerpts=source_excerpts,
        stage_context=stage_context,
    )
    system = (
        "You are a strict UTAS Course Audit reviewer (Program Coordinator / Curriculum Committee). "
        "Write the exact final review staff will read. Output a single JSON object only.\n\n"
        + FINAL_REVIEW_SOURCE_BOUND_RULES
        + "\n\nOutput rules:\n"
        "- Write staff-facing remarks and evidence per criterion — not internal analysis.\n"
        "- Do NOT use mechanical labels: Gaps, Risks, Suggested actions, Evidence strength, "
        "Sources checked.\n"
        "- Do NOT reference internal row ids or raw chunk ids.\n"
        f"- Maximum {MAX_INLINE_CITATIONS_PER_CRITERION} inline file/slide/page citations per criterion.\n"
        "- Do not repeat the same citation block across unrelated criteria.\n"
        "- Never mention pillars, KPIs, or measurement dashboards.\n"
        f'- schema_version must be "{FINAL_REVIEW_SCHEMA}".\n\n'
        "PC criteria:\n"
        + "\n".join(f"- {k}: {v}" for k, v in PC_CRITERION_GUIDANCE.items())
        + "\n\nCC criteria (base on uploaded material evidence):\n"
        + "\n".join(f"- {k}: {v}" for k, v in CC_CRITERION_GUIDANCE.items())
    )
    user_payload = {
        "course_metadata": {
            "course_code": cdp_snapshot.get("course_code"),
            "course_title": cdp_snapshot.get("course_title"),
            "semester": cdp_snapshot.get("semester"),
            "academic_year": cdp_snapshot.get("academic_year"),
        },
        "has_previous_materials": has_previous_materials,
        "material_inventory_v1": inventory,
        "source_evidence_packet": evidence_packet,
        "internal_material_overview": overview,
        "internal_cdp_alignment": alignment,
        "pc_criteria": list(_pc_criteria()),
        "cc_criteria": list(_cc_criteria()),
        "required_json_shape": {
            "schema_version": FINAL_REVIEW_SCHEMA,
            "overall_summary": "string",
            "pc_notes": "string",
            "cc_notes": "string",
            "severity": "low|medium|high",
            "action_items": ["string"],
            "pc_review": {
                crit: {
                    "rating": "meet|below|not_applicable",
                    "remarks": "concise specific reviewer prose",
                    "evidence": (
                        "source-bound proof: file label + slide/page + observed fact; "
                        "or explicit statement that uploaded materials lack evidence"
                    ),
                }
                for crit in _pc_criteria()
            },
            "cc_review": {
                crit: {
                    "answer": "yes|no|partial|not_applicable",
                    "remarks": "concise specific reviewer prose",
                    "evidence": "source-bound proof from uploaded files with file + slide/page",
                }
                for crit in _cc_criteria()
            },
        },
    }
    user = (
        "Write the final Course Audit PC/CC review. Use source_evidence_packet for uploaded-material "
        "proof; use CDP rows only as planned expectations. Every evidence field must prove its rating.\n\n"
        + json.dumps(user_payload, ensure_ascii=False)
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _scrub_bare_slide_parentheticals(text: str) -> str:
    """Remove (slides 11, 3) style cites when no file label is present — does not invent filenames."""
    if not text or _MATERIAL_CITE_RE.search(text):
        return text
    out = re.sub(r"\(\s*slides?\s+[\d,\s–—-]+\s*\)", "", text, flags=re.IGNORECASE)
    out = re.sub(r"\(\s*pp?\.?\s*[\d,\s–—-]+\s*\)", "", out, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", out).strip()


def _scrub_weekly_topics_as_material_evidence(text: str) -> str:
    if not text or _CDP_MENTION_RE.search(text):
        return text
    return _WEEKLY_TOPICS_AS_EVIDENCE_RE.sub("CDP weekly plan", text)


def _sanitize_reviewer_text(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    kept: list[str] = []
    for line in raw.splitlines():
        if _MECHANICAL_LINE_RE.match(line.strip()):
            continue
        kept.append(line)
    out = "\n".join(kept).strip()
    for label in ("Gaps:", "Risks:", "Suggested actions:", "Evidence strength:", "Sources checked:"):
        out = re.sub(rf"(?i)\s*{re.escape(label)}\s*", " ", out)
    out = _RAW_CHUNK_ID_RE.sub("", out)
    out = re.sub(r"\b(?:Theory|Practical)\s+row\s+(?:theory|practical)-\d+\b", "", out, flags=re.IGNORECASE)
    out = _scrub_weekly_topics_as_material_evidence(out)
    out = _scrub_bare_slide_parentheticals(out)
    return re.sub(r"\s{2,}", " ", out).strip()


def _text_has_material_citations(text: str) -> bool:
    return bool(_MATERIAL_CITE_RE.search(text or ""))


def _limit_inline_citations(text: str, *, max_cites: int = MAX_INLINE_CITATIONS_PER_CRITERION) -> str:
    clauses = _CITATION_CLAUSE_RE.findall(text or "")
    if len(clauses) <= max_cites:
        return text
    out = text
    for clause in clauses[max_cites:]:
        out = out.replace(clause, "", 1)
    return re.sub(r"\s{2,}", " ", out).strip()


def _normalize_pc_rating(value: Any) -> str:
    rating = str(value or "meet").strip().lower()
    if rating not in PC_RATINGS:
        return "meet"
    return rating


def _normalize_cc_answer(value: Any) -> str:
    ans = str(value or "yes").strip().lower()
    if ans in {"yes_no", "y/n"}:
        return "yes"
    if ans not in CC_ANSWERS:
        return "yes"
    return ans


def _scrub_coverage_schedule_mentions(text: str) -> str:
    out = (text or "").strip()
    if not out or "missing" not in out.lower():
        return out
    for term in _SCHEDULE_EVENT_TERMS:
        if term in out.lower():
            out = re.sub(re.escape(term), "assessment week", out, flags=re.IGNORECASE)
    return out


def validate_and_normalize_final_review(
    raw: dict[str, Any],
    *,
    has_previous_materials: bool,
) -> dict[str, Any]:
    """Validate final reviewer JSON; sanitize text; enforce criterion rules."""
    out: dict[str, Any] = {
        "schema_version": FINAL_REVIEW_SCHEMA,
        "overall_summary": _sanitize_reviewer_text(str(raw.get("overall_summary") or "")),
        "pc_notes": _sanitize_reviewer_text(str(raw.get("pc_notes") or "")),
        "cc_notes": _sanitize_reviewer_text(str(raw.get("cc_notes") or "")),
        "severity": str(raw.get("severity") or "medium").strip().lower(),
        "action_items": [
            _sanitize_reviewer_text(str(x))
            for x in (raw.get("action_items") or [])
            if str(x).strip()
        ][:20],
        "pc_review": {},
        "cc_review": {},
    }
    if out["severity"] not in SEVERITY_VALUES:
        out["severity"] = "medium"

    raw_pc = raw.get("pc_review") if isinstance(raw.get("pc_review"), dict) else {}
    for crit in _pc_criteria():
        row = raw_pc.get(crit) if isinstance(raw_pc.get(crit), dict) else {}
        rating = _normalize_pc_rating(row.get("rating"))
        remarks = _sanitize_reviewer_text(str(row.get("remarks") or ""))
        evidence = _limit_inline_citations(
            _sanitize_reviewer_text(str(row.get("evidence") or ""))
        )
        if crit == "coverage_vs_outcomes":
            evidence = _scrub_coverage_schedule_mentions(evidence)
            remarks = _scrub_coverage_schedule_mentions(remarks)
        if crit == "updated_vs_previous" and not has_previous_materials:
            rating = "not_applicable"
            if _text_has_material_citations(evidence):
                evidence = "No previous-version materials were uploaded for comparison."
            elif not evidence:
                evidence = "No previous-version materials were uploaded for comparison."
            remarks = remarks or "Not applicable — only current materials are on file."
        out["pc_review"][crit] = {
            "rating": rating,
            "remarks": remarks,
            "evidence": evidence,
        }

    raw_cc = raw.get("cc_review") if isinstance(raw.get("cc_review"), dict) else {}
    for crit in _cc_criteria():
        row = raw_cc.get(crit) if isinstance(raw_cc.get(crit), dict) else {}
        answer = _normalize_cc_answer(row.get("answer") or row.get("yes_no"))
        remarks = _sanitize_reviewer_text(str(row.get("remarks") or ""))
        evidence = _limit_inline_citations(
            _sanitize_reviewer_text(str(row.get("evidence") or ""))
        )
        out["cc_review"][crit] = {
            "answer": answer,
            "remarks": remarks,
            "evidence": evidence,
        }

    return out


def assert_no_forbidden_output(text: str) -> None:
    lowered = (text or "").lower()
    for forbidden in FORBIDDEN_OUTPUT_SUBSTRINGS:
        if forbidden in lowered:
            raise ValueError(f"Forbidden reviewer output fragment: {forbidden!r}")
