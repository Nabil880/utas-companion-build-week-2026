"""
Course Audit AI — direct source-rich review (CA-AI-3A).

One OpenAI call over a large, structured handout packet (not staged summaries).
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from django.conf import settings

from apps.platform_ai.client import call_openai_chat_json, raise_schema_error
from apps.platform_ai.errors import PlatformAIError

from .ai_material_coverage import build_cdp_topic_index
from .audit_pipeline import HandoutChunk
from .cdp_bundle import build_llm_cdp_bundle
from .cdp_row_classification import is_teaching_content_row, schedule_context_rows, teaching_rows
from .models import CourseAuditRequest

JsonCall = Callable[..., tuple[dict[str, Any], str]]

DIRECT_REVIEW_SCHEMA = "course_audit_direct_review_v1"
DIRECT_BUNDLE_SCHEMA = "course_audit_direct_review_bundle_v1"

PC_CRITERIA: tuple[str, ...] = (
    "coverage_vs_outcomes",
    "updated_vs_previous",
    "innovative_methods",
    "logical_sequence",
)

CC_CRITERIA: tuple[str, ...] = (
    "template_utilized",
    "outcomes_per_chapter",
    "numbering_structure",
    "linguistic_clarity",
    "organization",
    "captions_present",
    "proper_citation",
    "relevant_references",
)

PC_RATINGS = frozenset({"meet", "below", "above", "not_applicable"})
CC_ANSWERS = frozenset({"yes", "no", "partial", "not_applicable"})
SEVERITY_VALUES = frozenset({"low", "medium", "high"})

_OPENING_SLIDES_PER_FILE = 4
_COMPACT_MAP_EXCERPT_CHARS = 220
_UNIT_FULL_TEXT_CAP = 3500
_PRIORITY_KEYWORDS = frozenset(
    {
        "clo",
        "outcome",
        "objectives",
        "learning outcome",
        "lesson focus",
        "chapter",
        "module",
        "reference",
        "bibliography",
        "template",
        "semester",
        "introduction",
        "sql",
        "pl/sql",
        "plsql",
        "normalization",
        "entity",
        "relationship",
        "er diagram",
        "erd",
        "dbms",
        "database",
        "practical",
        "lab",
        "experiment",
        "kahoot",
        "case study",
        "flipped",
    }
)

_MECHANICAL_LINE_RE = re.compile(
    r"(?i)^\s*(Gaps|Risks|Suggested actions|Evidence strength|Sources checked)\s*:"
)
_RAW_CHUNK_ID_RE = re.compile(
    r"\b(?:THEORY|LAB)_(?:CURRENT|PREVIOUS)\|[^\s,;)]+",
    re.IGNORECASE,
)

PC_CRITERION_GUIDANCE: dict[str, str] = {
    "coverage_vs_outcomes": (
        "Evaluate whether uploaded teaching materials support course CLOs and key CDP teaching "
        "content. Do not treat exam/test/submission/revision/holiday weeks as missing handouts. "
        "If practical CDP rows exist but no lab/practical files were uploaded, state that separately."
    ),
    "updated_vs_previous": (
        "Compare current vs previous uploaded files only when previous files exist. Otherwise "
        "not_applicable with evidence stating no previous version was provided."
    ),
    "innovative_methods": (
        "Judge uploaded materials only. If CDP plans Kahoot/flipped/case studies but files do not "
        "show them, say CDP states … but uploaded materials do not show sufficient evidence."
    ),
    "logical_sequence": (
        "Judge whether uploaded material sequence supports learning progression; cite file + "
        "slide/page progression where possible."
    ),
}

CC_CRITERION_GUIDANCE: dict[str, str] = {
    "template_utilized": (
        "Look for course code, title, semester, department, author, version, headers/footers in "
        "uploaded files. Cite file + slide/page."
    ),
    "outcomes_per_chapter": (
        "Check chapter/module-level outcomes or lesson focus in materials, not only global CLOs."
    ),
    "numbering_structure": "Check numbering and heading hierarchy; cite examples.",
    "linguistic_clarity": "Cite concrete examples; avoid unsupported generic claims.",
    "organization": "Check module/topic flow and navigability.",
    "captions_present": (
        "Use text-extracted captions/labels only. If not visible in extracted text, say caption "
        "evidence is not visible in extraction — do not invent visual inspection."
    ),
    "proper_citation": "Cite reference/bibliography slides or pages.",
    "relevant_references": "Judge relevance of references shown in materials.",
}

_DIRECT_SYSTEM_PROMPT = (
    "You are a strict but fair UTAS Program Coordinator and Curriculum Committee reviewer.\n"
    "Write like a human reviewer preparing the official course audit checklist.\n"
    "Output a single JSON object only.\n\n"
    "Rules:\n"
    "- Use uploaded materials as evidence. The CDP is the expected plan, not proof of delivery.\n"
    "- Do not reward planned activities unless uploaded files show them.\n"
    "- Cite file label + slide/page when metadata exists in the material packet.\n"
    "- Do not invent slide/page numbers.\n"
    "- Do not treat exam/test/submission weeks as missing teaching handouts.\n"
    "- If no practical/lab files were uploaded, say so explicitly instead of blaming theory slides.\n"
    "- Each criterion needs specific remarks and specific evidence.\n"
    "- Avoid vague phrases ('materials generally', 'it appears', 'some sections') without a source.\n"
    "- Do NOT use labels: Gaps, Risks, Suggested actions, Evidence strength, Sources checked.\n"
    "- Never mention pillars, KPIs, or measurement dashboards.\n"
    f'- schema_version must be "{DIRECT_REVIEW_SCHEMA}".'
)


class CourseAuditDirectPipelineError(Exception):
    def __init__(self, stage: str, cause: PlatformAIError) -> None:
        self.stage = stage
        self.cause = cause
        super().__init__(cause.user_message)


def _direct_max_chars() -> int:
    return max(10_000, int(getattr(settings, "COURSE_AUDIT_AI_DIRECT_MAX_CHARS", 70_000)))


def _model_timeout() -> tuple[str, int]:
    model = (getattr(settings, "COURSE_AUDIT_AI_MODEL", None) or "").strip() or "gpt-4o-mini"
    timeout = int(getattr(settings, "COURSE_AUDIT_AI_TIMEOUT", 180))
    return model, timeout


def _parse_unit_number(unit: str) -> tuple[str, int | None]:
    raw = (unit or "").strip()
    m = re.match(r"(?i)^slide\s+(\d+)\s*$", raw)
    if m:
        return "slide", int(m.group(1))
    m = re.match(r"(?i)^page\s+(\d+)\s*$", raw)
    if m:
        return "page", int(m.group(1))
    return raw or "unit", None


def _file_label(path: str) -> str:
    return path.split("/")[-1].split("\\")[-1]


def _topic_keywords(cdp_bundle: dict[str, Any]) -> set[str]:
    words: set[str] = set()
    weekly = (cdp_bundle or {}).get("weekly") or {}
    for rows in (weekly.get("theory_rows") or []) + (weekly.get("practical_rows") or []):
        if not isinstance(rows, dict):
            continue
        if not is_teaching_content_row(
            {
                "topic_title": rows.get("topic"),
                "teaching_methods": rows.get("methods"),
                "assessment_methods": rows.get("assessment"),
            }
        ):
            continue
        blob = " ".join(
            str(rows.get(k) or "")
            for k in ("topic", "clos", "methods", "assessment")
        ).lower()
        for tok in re.findall(r"[a-z0-9]{3,}", blob):
            if len(tok) >= 3:
                words.add(tok)
    words.update(_PRIORITY_KEYWORDS)
    return words


def _score_unit(
    chunk: HandoutChunk,
    *,
    file_index: int,
    unit_index: int,
    total_units_in_file: int,
    keywords: set[str],
    is_lab: bool,
) -> int:
    score = 0
    if unit_index < _OPENING_SLIDES_PER_FILE:
        score += 40
    if unit_index >= max(0, total_units_in_file - 3):
        score += 15
    text = ((chunk.get("text") or "") + " " + (chunk.get("heading") or "")).lower()
    caps = " ".join(chunk.get("captions") or []).lower()
    combined = text + " " + caps
    for kw in keywords:
        if kw in combined:
            score += 12
    if is_lab:
        score += 25
    if chunk.get("captions"):
        score += 8
    if "reference" in combined or "bibliography" in combined:
        score += 30
    if "learning outcome" in combined or "lesson focus" in combined or "clo" in combined:
        score += 25
    if "chapter" in combined or "module" in combined:
        score += 10
    return score


def _enriched_units(
    *,
    chunks: list[HandoutChunk],
    bucket: str,
) -> list[dict[str, Any]]:
    by_file: dict[str, list[HandoutChunk]] = {}
    for ch in chunks:
        fn = str(ch.get("file") or "unknown")
        by_file.setdefault(fn, []).append(ch)
    out: list[dict[str, Any]] = []
    for fi, fname in enumerate(sorted(by_file.keys())):
        ordered = sorted(
            by_file[fname],
            key=lambda c: (_parse_unit_number(str(c.get("unit") or ""))[1] or 10**9),
        )
        for ui, ch in enumerate(ordered):
            unit_type, unit_num = _parse_unit_number(str(ch.get("unit") or ""))
            label = _file_label(fname)
            text = (ch.get("text") or "").strip()
            out.append(
                {
                    "bucket": bucket,
                    "file": fname,
                    "file_label": label,
                    "unit": ch.get("unit"),
                    "unit_type": unit_type,
                    "unit_number": unit_num,
                    "heading": (ch.get("heading") or "").strip()[:200],
                    "text": text,
                    "text_chars": len(text),
                    "captions": list(ch.get("captions") or [])[:6],
                    "category": ch.get("category") or "",
                    "_file_index": fi,
                    "_unit_index": ui,
                    "_total_in_file": len(ordered),
                }
            )
    return out


def select_direct_material_units(
    units: list[dict[str, Any]],
    *,
    keywords: set[str],
    max_chars: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, bool]:
    """
    Return (compact_map, expanded_units, chars_sent, cap_applied).

    compact_map lists every unit with short excerpt; expanded_units holds full text selections.
    """
    if not units:
        return [], [], 0, False

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for u in units:
        is_lab = "lab" in (u.get("bucket") or "").lower() or u.get("category") == "lab"
        sc = _score_unit(
            u,
            file_index=u["_file_index"],
            unit_index=u["_unit_index"],
            total_units_in_file=u["_total_in_file"],
            keywords=keywords,
            is_lab=is_lab,
        )
        scored.append((sc, u["_file_index"] * 10_000 + u["_unit_index"], u))
    scored.sort(key=lambda t: (-t[0], t[1]))

    compact_map: list[dict[str, Any]] = []
    for u in units:
        compact_map.append(
            {
                "file_label": u["file_label"],
                "unit": u["unit"],
                "heading": u["heading"],
                "excerpt": (u["text"] or "")[:_COMPACT_MAP_EXCERPT_CHARS],
                "captions": u["captions"],
            }
        )

    compact_chars = len(json.dumps(compact_map, ensure_ascii=False))

    def _unit_entry(u: dict[str, Any]) -> dict[str, Any]:
        return {
            "file_label": u["file_label"],
            "unit": u["unit"],
            "heading": u["heading"],
            "text": (u["text"] or "")[:_UNIT_FULL_TEXT_CAP],
            "captions": u["captions"],
            "bucket": u["bucket"],
        }

    total_expand_chars = sum(len(_unit_entry(u)["text"]) + 100 for u in units)
    if total_expand_chars + compact_chars <= max_chars:
        expanded = [_unit_entry(u) for u in units]
        return compact_map, expanded, total_expand_chars + compact_chars, False

    expanded: list[dict[str, Any]] = []
    used = compact_chars
    cap_applied = False
    seen_ids: set[tuple[str, str]] = set()

    for _sc, _ord, u in scored:
        key = (u["file"], u["unit"])
        if key in seen_ids:
            continue
        body = (u["text"] or "")[:_UNIT_FULL_TEXT_CAP]
        entry = {
            "file_label": u["file_label"],
            "unit": u["unit"],
            "heading": u["heading"],
            "text": body,
            "captions": u["captions"],
            "bucket": u["bucket"],
        }
        entry_chars = len(body) + len(u["heading"]) + 80
        if used + entry_chars > max_chars and expanded:
            cap_applied = True
            continue
        if used + entry_chars > max_chars and not expanded:
            # first unit must fit — truncate
            remain = max(500, max_chars - used - 120)
            entry["text"] = body[:remain]
            entry_chars = len(entry["text"]) + 120
            cap_applied = True
        expanded.append(entry)
        seen_ids.add(key)
        used += entry_chars
        if used >= max_chars:
            cap_applied = True
            break

    if not expanded and units:
        u = units[0]
        body = (u["text"] or "")[: min(_UNIT_FULL_TEXT_CAP, max_chars - 200)]
        expanded.append(
            {
                "file_label": u["file_label"],
                "unit": u["unit"],
                "heading": u["heading"],
                "text": body,
                "captions": u["captions"],
                "bucket": u["bucket"],
            }
        )
        used = len(body) + 200

    return compact_map, expanded, used, cap_applied


def build_direct_review_packet(
    *,
    request: CourseAuditRequest,
    cdp_bundle: dict[str, Any],
    theory_current: list[HandoutChunk],
    theory_previous: list[HandoutChunk] | None,
    lab_current: list[HandoutChunk] | None,
    lab_previous: list[HandoutChunk] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build source-rich review packet and summary stats for persistence."""
    doc = request.cdp_document
    course = request.course
    topic_index = build_cdp_topic_index(cdp_bundle)
    teaching_theory = teaching_rows(topic_index.get("theory_rows") or [])
    teaching_practical = teaching_rows(topic_index.get("practical_rows") or [])
    schedule = schedule_context_rows(
        (topic_index.get("theory_rows") or []) + (topic_index.get("practical_rows") or [])
    )

    units: list[dict[str, Any]] = []
    units.extend(_enriched_units(chunks=theory_current, bucket="THEORY_CURRENT"))
    if theory_previous:
        units.extend(_enriched_units(chunks=theory_previous, bucket="THEORY_PREVIOUS"))
    if lab_current:
        units.extend(_enriched_units(chunks=lab_current, bucket="LAB_CURRENT"))
    if lab_previous:
        units.extend(_enriched_units(chunks=lab_previous, bucket="LAB_PREVIOUS"))

    keywords = _topic_keywords(cdp_bundle)
    max_chars = _direct_max_chars()
    compact_map, expanded_units, direct_chars, cap_applied = select_direct_material_units(
        units,
        keywords=keywords,
        max_chars=max_chars,
    )

    course_info = (cdp_bundle or {}).get("course", {}) or {}
    uploaded_files = sorted({u["file_label"] for u in units})

    packet: dict[str, Any] = {
        "audit_metadata": {
            "audit_request_id": request.id,
            "course_code": course.code if course else course_info.get("course_code"),
            "course_title": course.title if course else course_info.get("course_title"),
            "semester": course_info.get("semester") or (doc.semester if doc else ""),
            "academic_year": course_info.get("academic_year") or (doc.academic_year if doc else ""),
            "purpose": "course_audit_direct_review",
            "uploaded_files": uploaded_files,
            "previous_materials_present": bool(theory_previous or lab_previous),
            "lab_materials_present": bool(lab_current),
            "theory_slide_count": len(theory_current),
            "lab_slide_count": len(lab_current or []),
        },
        "cdp_expectations": {
            "goals": (cdp_bundle.get("goals_text") or "")[:4000],
            "clos": (cdp_bundle.get("clos_table") or "")[:4000],
            "sources": (cdp_bundle.get("sources_text") or "")[:2000],
            "teaching_content_theory_rows": teaching_theory,
            "teaching_content_practical_rows": teaching_practical,
            "schedule_context_rows": [
                {
                    "week": r.get("week"),
                    "topic_title": r.get("topic_title"),
                    "note": "Schedule/assessment context — not missing handout coverage.",
                }
                for r in schedule
            ],
            "assessment_plan_note": (
                "Assessment/exam/test/submission rows are schedule context, not teachable handout topics."
            ),
        },
        "material_source": {
            "compact_slide_page_map": compact_map,
            "expanded_units": expanded_units,
            "usage_note": (
                "Use expanded_units as primary evidence (full extracted text). compact_slide_page_map "
                "covers the full deck outline when cap limits expanded text."
            ),
        },
        "criterion_definitions": {
            "pc": PC_CRITERION_GUIDANCE,
            "cc": CC_CRITERION_GUIDANCE,
        },
    }

    summary = {
        "uploaded_files": uploaded_files,
        "slides_pages_extracted": len(units),
        "direct_material_chars_sent": direct_chars,
        "cap_applied": cap_applied,
        "direct_max_chars": max_chars,
        "previous_materials_present": bool(theory_previous or lab_previous),
        "lab_materials_present": bool(lab_current),
        "expanded_unit_count": len(expanded_units),
        "compact_map_unit_count": len(compact_map),
    }
    return packet, summary


def build_direct_review_messages(
    packet: dict[str, Any],
    *,
    has_previous_materials: bool,
) -> list[dict[str, str]]:
    user_payload = {
        "has_previous_materials": has_previous_materials,
        "review_packet": packet,
        "required_json_shape": {
            "schema_version": DIRECT_REVIEW_SCHEMA,
            "overall_summary": "string",
            "pc_notes": "string",
            "cc_notes": "string",
            "severity": "low|medium|high",
            "action_items": ["string"],
            "pc_review": {
                crit: {
                    "rating": "meet|below|above|not_applicable",
                    "remarks": "string",
                    "evidence": "string",
                }
                for crit in PC_CRITERIA
            },
            "cc_review": {
                crit: {
                    "answer": "yes|no|partial|not_applicable",
                    "remarks": "string",
                    "evidence": "string",
                }
                for crit in CC_CRITERIA
            },
        },
    }
    user = (
        "Write the Course Audit PC and CC checklist review from the review_packet. "
        "Ground every evidence field in uploaded material units with file + slide/page when available.\n\n"
        + json.dumps(user_payload, ensure_ascii=False)
    )
    return [{"role": "system", "content": _DIRECT_SYSTEM_PROMPT}, {"role": "user", "content": user}]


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
    return re.sub(r"\s{2,}", " ", out).strip()


def _normalize_pc_rating(value: Any) -> str:
    rating = str(value or "meet").strip().lower()
    return rating if rating in PC_RATINGS else "meet"


def _normalize_cc_answer(value: Any) -> str:
    ans = str(value or "yes").strip().lower()
    if ans in {"yes", "y", "true"}:
        return "yes"
    if ans in {"no", "n", "false"}:
        return "no"
    if ans in {"partial", "partially"}:
        return "partial"
    if ans in {"not_applicable", "not applicable", "n/a", "na"}:
        return "not_applicable"
    return "yes" if ans not in CC_ANSWERS else ans


def validate_and_normalize_direct_review(
    raw: dict[str, Any],
    *,
    has_previous_materials: bool,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "schema_version": DIRECT_REVIEW_SCHEMA,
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
    for crit in PC_CRITERIA:
        row = raw_pc.get(crit) if isinstance(raw_pc.get(crit), dict) else {}
        rating = _normalize_pc_rating(row.get("rating"))
        remarks = _sanitize_reviewer_text(str(row.get("remarks") or ""))
        evidence = _sanitize_reviewer_text(str(row.get("evidence") or ""))
        if crit == "updated_vs_previous" and not has_previous_materials:
            rating = "not_applicable"
            if not evidence or re.search(r"\.(?:pdf|pptx|ppt)\b", evidence, re.I):
                evidence = "No previous-version materials were uploaded for comparison."
            remarks = remarks or "Not applicable — only current materials are on file."
        out["pc_review"][crit] = {"rating": rating, "remarks": remarks, "evidence": evidence}

    raw_cc = raw.get("cc_review") if isinstance(raw.get("cc_review"), dict) else {}
    for crit in CC_CRITERIA:
        row = raw_cc.get(crit) if isinstance(raw_cc.get(crit), dict) else {}
        answer = _normalize_cc_answer(row.get("answer") or row.get("rating") or row.get("yes_no"))
        remarks = _sanitize_reviewer_text(str(row.get("remarks") or ""))
        evidence = _sanitize_reviewer_text(str(row.get("evidence") or ""))
        out["cc_review"][crit] = {"answer": answer, "remarks": remarks, "evidence": evidence}

    return out


def map_direct_review_to_legacy_result(
    direct_review: dict[str, Any],
    *,
    has_previous_materials: bool,
) -> dict[str, Any]:
    """Map validated direct review to legacy audit_result_json (no prose fabrication)."""
    final = validate_and_normalize_direct_review(
        direct_review,
        has_previous_materials=has_previous_materials,
    )
    pc_review = [
        {
            "criterion": crit,
            "rating": (final.get("pc_review") or {}).get(crit, {}).get("rating", "meet"),
            "evidence": (final.get("pc_review") or {}).get(crit, {}).get("evidence", ""),
            "remarks": (final.get("pc_review") or {}).get(crit, {}).get("remarks", ""),
        }
        for crit in PC_CRITERIA
    ]
    cc_review = [
        {
            "criterion": crit,
            "yes_no": (final.get("cc_review") or {}).get(crit, {}).get("answer", "yes"),
            "evidence": (final.get("cc_review") or {}).get(crit, {}).get("evidence", ""),
            "remarks": (final.get("cc_review") or {}).get(crit, {}).get("remarks", ""),
        }
        for crit in CC_CRITERIA
    ]
    summary = str(final.get("overall_summary") or "").strip()
    pc_notes = str(final.get("pc_notes") or "").strip()
    cc_notes = str(final.get("cc_notes") or "").strip()
    if pc_notes or cc_notes:
        parts = [p for p in (summary, pc_notes, cc_notes) if p]
        summary = "\n\n".join(parts)
    return {
        "pc_review": pc_review,
        "cc_review": cc_review,
        "overall_summary": summary,
        "action_items": list(final.get("action_items") or []),
        "trace": [],
    }


def _validate_schema_version(data: dict, expected: str, *, correlation_id: str, model: str | None) -> None:
    got = str((data or {}).get("schema_version") or "").strip()
    if got != expected:
        raise_schema_error(
            message=f"Expected schema_version={expected!r}, got {got!r}.",
            correlation_id=correlation_id,
            model=model,
        )


def execute_course_audit_direct_pipeline(
    request: CourseAuditRequest,
    user,
    *,
    correlation_id: str = "",
    call_json: JsonCall | None = None,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """
    Run CA-AI-3A direct source-rich review (single OpenAI JSON call).

    Returns (legacy_result, pipeline_outputs_bundle, model_used).
    """
    del user
    from apps.course_audit.services import load_upload_corpora  # noqa: PLC0415

    doc = request.cdp_document
    if not doc:
        raise ValueError("Course audit request has no linked CDP document.")

    bundle = build_llm_cdp_bundle(doc)
    theory_current, theory_previous, lab_current, lab_previous = load_upload_corpora(request)
    has_previous = bool(theory_previous or lab_previous)

    packet, source_summary = build_direct_review_packet(
        request=request,
        cdp_bundle=bundle,
        theory_current=theory_current,
        theory_previous=theory_previous,
        lab_current=lab_current,
        lab_previous=lab_previous,
    )
    messages = build_direct_review_messages(packet, has_previous_materials=has_previous)

    cid = correlation_id or ""
    fn = call_json or call_openai_chat_json
    model, timeout = _model_timeout()

    try:
        raw, model_used = fn(
            messages,
            purpose="course_audit_ai_direct_review",
            correlation_id=cid or None,
            model=model,
            timeout=timeout,
        )
    except PlatformAIError as exc:
        raise CourseAuditDirectPipelineError("direct_review", exc) from exc

    _validate_schema_version(raw, DIRECT_REVIEW_SCHEMA, correlation_id=cid, model=model_used)
    final_review = validate_and_normalize_direct_review(raw, has_previous_materials=has_previous)
    legacy = map_direct_review_to_legacy_result(final_review, has_previous_materials=has_previous)

    pipeline_bundle: dict[str, Any] = {
        "schema_version": DIRECT_BUNDLE_SCHEMA,
        "model_used": model_used,
        "source_packet_summary": source_summary,
        "final_review": final_review,
    }
    return legacy, pipeline_bundle, model_used
