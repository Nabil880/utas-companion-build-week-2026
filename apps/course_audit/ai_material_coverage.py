"""
Course Audit AI — large material coverage engine (CA-AI-2C).

Deterministic chunking, CDP topic indexing, chunk-level AI map batches,
and deterministic reduction to ``material_evidence_matrix``.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from django.conf import settings

from .audit_pipeline import HandoutChunk
from .cdp_row_classification import annotate_cdp_topic_row, is_teaching_content_row, schedule_context_rows

CHUNK_MAP_SCHEMA = "course_audit_chunk_evidence_map_v1"
CDP_TOPIC_INDEX_SCHEMA = "cdp_topic_index_v1"
MATRIX_SCHEMA = "material_evidence_matrix_v1"
CHUNK_MAP_MISSING_REFS_FALLBACK_LIMITATION = "course_audit_chunk_map_missing_refs_fallback_used"
EVIDENCE_REFERENCE_SHAPE = {
    "source_label": "string (short label, e.g. page 3 or slide 2)",
    "file_label": "string (file name only)",
    "page": "integer or null — only if supplied in chunk source metadata",
    "page_range": "string or null — e.g. 5-6 when a span is known",
    "slide": "integer or null — only if supplied in chunk source metadata",
    "chunk_id": "string",
    "evidence_snippet": "short excerpt or paraphrase (max ~200 chars)",
    "relevance": "why this supports the topic/checklist item",
}


def _coverage_settings() -> tuple[int, int, int, int, int]:
    chunk_chars = max(500, int(getattr(settings, "COURSE_AUDIT_AI_CHUNK_CHARS", 7000)))
    overlap = max(0, int(getattr(settings, "COURSE_AUDIT_AI_CHUNK_OVERLAP_CHARS", 600)))
    overlap = min(overlap, chunk_chars // 2)
    per_file = max(1, int(getattr(settings, "COURSE_AUDIT_AI_MAX_CHUNKS_PER_FILE", 40)))
    per_job = max(1, int(getattr(settings, "COURSE_AUDIT_AI_MAX_CHUNKS_PER_JOB", 120)))
    batch = max(1, int(getattr(settings, "COURSE_AUDIT_AI_CHUNK_BATCH_SIZE", 5)))
    return chunk_chars, overlap, per_file, per_job, batch


def bucket_to_source_type(bucket: str) -> str:
    if bucket == "THEORY_CURRENT":
        return "lecture_handout_current"
    if bucket == "THEORY_PREVIOUS":
        return "lecture_handout_previous"
    if bucket == "LAB_CURRENT":
        return "practical_lab_handout_current"
    if bucket == "LAB_PREVIOUS":
        return "practical_lab_handout_previous"
    return "supporting_material"


def _unit_sort_key(unit: str) -> tuple[int, str]:
    m = re.search(r"(\d+)", unit or "")
    return (int(m.group(1)) if m else 10**9, unit or "")


def _ordered_chunks_for_file(chunks: List[HandoutChunk]) -> List[HandoutChunk]:
    return sorted(chunks, key=lambda c: _unit_sort_key(str(c.get("unit") or "")))


def parse_handout_unit(unit: str) -> dict[str, Any]:
    """Parse ``page N`` / ``slide N`` from extraction unit labels. Never invents numbers."""
    raw = (unit or "").strip()
    page: int | None = None
    slide: int | None = None
    m = re.match(r"(?i)^page\s+(\d+)\s*$", raw)
    if m:
        page = int(m.group(1))
    m = re.match(r"(?i)^slide\s+(\d+)\s*$", raw)
    if m:
        slide = int(m.group(1))
    return {
        "unit_label": raw,
        "page": page,
        "slide": slide,
        "page_metadata_available": page is not None,
        "slide_metadata_available": slide is not None,
    }


def handout_chunk_to_source_unit(ch: HandoutChunk, *, file_label: str) -> dict[str, Any]:
    parsed = parse_handout_unit(str(ch.get("unit") or ""))
    return {
        "file": str(ch.get("file") or ""),
        "file_label": file_label,
        "unit_label": parsed["unit_label"],
        "page": parsed["page"],
        "slide": parsed["slide"],
        "page_metadata_available": parsed["page_metadata_available"],
        "slide_metadata_available": parsed["slide_metadata_available"],
        "heading": (str(ch.get("heading") or "") or "").strip()[:120],
    }


def _as_int_or_none(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    s = str(value).strip()
    return int(s) if s.isdigit() else None


def normalize_evidence_reference(ref: dict[str, Any] | None, *, chunk_catalog: dict[str, dict] | None = None) -> dict[str, Any]:
    """Canonical evidence reference; fills file/page from chunk catalog when model omits them."""
    r = dict(ref or {})
    cid = str(r.get("chunk_id") or "").strip()
    cat = (chunk_catalog or {}).get(cid) if cid else None
    file_label = str(r.get("file_label") or (cat or {}).get("file_label") or "").strip()
    if not file_label and cat:
        file_label = str(cat.get("file") or "").split("/")[-1].split("\\")[-1]
    page = _as_int_or_none(r.get("page"))
    slide = _as_int_or_none(r.get("slide"))
    if page is None and cat and cat.get("page_start") is not None:
        page = _as_int_or_none(cat.get("page_start"))
    if slide is None and cat and cat.get("slide_start") is not None:
        slide = _as_int_or_none(cat.get("slide_start"))
    if cat and not cat.get("page_metadata_available"):
        page = None
    if cat and not cat.get("slide_metadata_available"):
        slide = None
    page_meta = bool(cat.get("page_metadata_available")) if cat else (page is not None)
    slide_meta = bool(cat.get("slide_metadata_available")) if cat else (slide is not None)
    page_range = str(r.get("page_range") or "").strip() or None
    if page_meta and not page_range and cat:
        ps, pe = cat.get("page_start"), cat.get("page_end")
        if ps is not None and pe is not None and ps != pe:
            page_range = f"{ps}-{pe}"
        elif ps is not None:
            page_range = str(ps)
    if not page_meta:
        page_range = None
    out: dict[str, Any] = {
        "source_label": str(r.get("source_label") or (cat or {}).get("source_label") or "").strip(),
        "file_label": file_label,
        "page": page,
        "page_range": page_range,
        "slide": slide,
        "chunk_id": cid,
        "evidence_snippet": str(r.get("evidence_snippet") or "").strip()[:220],
        "relevance": str(r.get("relevance") or "").strip()[:400],
        "page_metadata_available": page_meta,
        "slide_metadata_available": slide_meta,
    }
    if not out["source_label"]:
        if out["page"] is not None:
            out["source_label"] = f"page {out['page']}"
        elif out["slide"] is not None:
            out["source_label"] = f"slide {out['slide']}"
        elif cat and (cat.get("source_units") or []):
            out["source_label"] = str((cat["source_units"][0] or {}).get("unit_label") or "")
    return out


def format_evidence_reference(ref: dict[str, Any]) -> str:
    """Single source citation for PC/CC evidence strings."""
    r = normalize_evidence_reference(ref)
    label = r.get("file_label") or "material"
    parts: list[str] = [label]
    page_range = r.get("page_range")
    page = r.get("page")
    slide = r.get("slide")
    if page_range:
        parts.append(f"pp. {page_range}" if "-" in str(page_range) else f"p. {page_range}")
    elif page is not None and r.get("page_metadata_available"):
        parts.append(f"p. {page}")
    elif slide is not None and r.get("slide_metadata_available"):
        parts.append(f"slide {slide}")
    elif r.get("chunk_id"):
        parts.append(f"chunk {r['chunk_id']}")
        if not r.get("page_metadata_available") and not r.get("slide_metadata_available"):
            parts.append("(page metadata not available)")
    snippet = r.get("evidence_snippet") or ""
    base = " ".join(parts)
    if snippet:
        return f"{base}: {snippet[:180]}"
    return base


def format_inline_material_citations(refs: list[dict[str, Any]], *, max_refs: int = 6) -> str:
    """Semicolon-separated file/page/slide citations for reviewer evidence (no mechanical label)."""
    if not refs:
        return ""
    formatted: list[str] = []
    seen: set[str] = set()
    for ref in refs:
        if not isinstance(ref, dict):
            continue
        line = format_evidence_reference(ref)
        if not line or line in seen:
            continue
        seen.add(line)
        formatted.append(line)
        if len(formatted) >= max_refs:
            break
    return "; ".join(formatted)


def format_sources_checked_line(refs: list[dict[str, Any]], *, max_refs: int = 6) -> str:
    """Deprecated label wrapper; prefer format_inline_material_citations for rendered output."""
    body = format_inline_material_citations(refs, max_refs=max_refs)
    if not body:
        return ""
    return body


def build_chunk_catalog(coverage_chunks: List[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """chunk_id → coverage chunk record for citation normalization."""
    return {str(c.get("chunk_id")): c for c in (coverage_chunks or []) if c.get("chunk_id")}


def reference_from_chunk_catalog(
    chunk: dict[str, Any],
    *,
    chunk_catalog: dict[str, dict[str, Any]] | None = None,
    evidence_snippet: str = "",
    relevance: str = "",
) -> dict[str, Any]:
    """Build a catalog-grounded evidence reference (never invents page/slide numbers)."""
    cid = str(chunk.get("chunk_id") or "").strip()
    catalog = dict(chunk_catalog or {})
    if cid and cid not in catalog:
        catalog[cid] = chunk
    return normalize_evidence_reference(
        {
            "chunk_id": cid,
            "file_label": chunk.get("file_label") or chunk.get("file"),
            "evidence_snippet": evidence_snippet[:220],
            "relevance": relevance[:400],
        },
        chunk_catalog=catalog,
    )


def build_fallback_refs_from_reviewed_chunks(
    reviewed_chunks: list[str],
    chunk_catalog: dict[str, dict[str, Any]],
    *,
    evidence_summary: str = "",
    max_refs: int = 4,
) -> list[dict[str, Any]]:
    """Deterministic refs from batch reviewed_chunks when the model omits evidence_references."""
    refs: list[dict[str, Any]] = []
    summary = (evidence_summary or "").strip()
    for i, cid in enumerate(reviewed_chunks):
        cid = str(cid or "").strip()
        if not cid or cid not in chunk_catalog:
            continue
        snippet = summary[:200] if i == 0 and summary else ""
        refs.append(
            reference_from_chunk_catalog(
                chunk_catalog[cid],
                chunk_catalog=chunk_catalog,
                evidence_snippet=snippet,
                relevance="Deterministic fallback from reviewed chunk in batch map.",
            )
        )
        if len(refs) >= max_refs:
            break
    return _dedupe_evidence_references(refs)


def normalize_chunk_map_batch_output(
    batch: dict[str, Any],
    *,
    chunk_catalog: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """
    Repair chunk-map AI output: preserve valid refs, strip hallucinated page/slide values,
    and attach catalog-grounded fallback refs when the model omits evidence_references.
    """
    out = dict(batch or {})
    reviewed = [str(x).strip() for x in (out.get("reviewed_chunks") or []) if str(x).strip()]
    limitations = [str(x).strip() for x in (out.get("limitations") or []) if str(x).strip()]
    fallback_used = False

    matched_rows: list[dict[str, Any]] = []
    for row in out.get("matched_cdp_rows") or []:
        if not isinstance(row, dict):
            continue
        r = dict(row)
        strength = str(r.get("match_strength") or "none").strip().lower()
        normed: list[dict[str, Any]] = []
        for ref in r.get("evidence_references") or []:
            if isinstance(ref, dict):
                nr = normalize_evidence_reference(ref, chunk_catalog=chunk_catalog)
                if nr.get("chunk_id") or nr.get("file_label"):
                    normed.append(nr)
        r["evidence_references"] = _dedupe_evidence_references(normed)

        if strength != "none" and not r["evidence_references"] and reviewed:
            fb = build_fallback_refs_from_reviewed_chunks(
                reviewed,
                chunk_catalog,
                evidence_summary=str(r.get("evidence_summary") or ""),
            )
            if fb:
                r["evidence_references"] = fb
                fallback_used = True
        matched_rows.append(r)
    out["matched_cdp_rows"] = matched_rows

    chunk_evidence_out: list[dict[str, Any]] = []
    for ce in out.get("chunk_evidence") or []:
        if not isinstance(ce, dict):
            continue
        ce2 = dict(ce)
        cid = str(ce2.get("chunk_id") or "").strip()
        refs: list[dict[str, Any]] = []
        for ref in ce2.get("evidence_references") or []:
            if isinstance(ref, dict):
                refs.append(normalize_evidence_reference(ref, chunk_catalog=chunk_catalog))
        if not refs and cid and cid in chunk_catalog:
            refs = [
                reference_from_chunk_catalog(
                    chunk_catalog[cid],
                    chunk_catalog=chunk_catalog,
                )
            ]
            fallback_used = True
        ce2["evidence_references"] = _dedupe_evidence_references(refs)
        chunk_evidence_out.append(ce2)

    if not chunk_evidence_out and reviewed:
        for cid in reviewed[:12]:
            if cid not in chunk_catalog:
                continue
            chunk_evidence_out.append(
                {
                    "chunk_id": cid,
                    "evidence_references": [
                        reference_from_chunk_catalog(
                            chunk_catalog[cid],
                            chunk_catalog=chunk_catalog,
                        )
                    ],
                }
            )
            fallback_used = True

    out["chunk_evidence"] = chunk_evidence_out

    if fallback_used and CHUNK_MAP_MISSING_REFS_FALLBACK_LIMITATION not in limitations:
        limitations.append(CHUNK_MAP_MISSING_REFS_FALLBACK_LIMITATION)
    out["limitations"] = limitations
    return out


def _dedupe_evidence_references(refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ref in refs:
        nr = normalize_evidence_reference(ref)
        key = "|".join(
            [
                nr.get("file_label") or "",
                str(nr.get("page_range") or nr.get("page") or ""),
                str(nr.get("slide") or ""),
                nr.get("chunk_id") or "",
                (nr.get("evidence_snippet") or "")[:80],
            ]
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(nr)
    return out


def _split_text_with_overlap(
    text: str,
    *,
    chunk_chars: int,
    overlap: int,
    max_chunks: int,
) -> List[str]:
    return [piece for piece, _s, _e in _split_text_with_overlap_ranges(
        text, chunk_chars=chunk_chars, overlap=overlap, max_chunks=max_chunks
    )]


def _split_text_with_overlap_ranges(
    text: str,
    *,
    chunk_chars: int,
    overlap: int,
    max_chunks: int,
) -> List[tuple[str, int, int]]:
    t = (text or "").strip()
    if not t:
        return []
    if len(t) <= chunk_chars:
        return [(t[:chunk_chars], 0, len(t))]
    out: List[tuple[str, int, int]] = []
    step = max(1, chunk_chars - overlap)
    pos = 0
    while pos < len(t) and len(out) < max_chunks:
        end = min(pos + chunk_chars, len(t))
        piece = t[pos:end]
        if not piece.strip():
            break
        out.append((piece, pos, end))
        pos += step
        if pos >= len(t):
            break
    return out


def _span_source_metadata(
    blocks: list[dict[str, Any]],
    start: int,
    end: int,
) -> tuple[list[dict[str, Any]], int | None, int | None, int | None, int | None, bool, bool]:
    """Map a character span in combined file text to page/slide metadata from handout units."""
    units: list[dict[str, Any]] = []
    pages: list[int] = []
    slides: list[int] = []
    for b in blocks:
        if b["end"] <= start or b["start"] >= end:
            continue
        su = b["source_unit"]
        units.append(su)
        if su.get("page") is not None:
            pages.append(int(su["page"]))
        if su.get("slide") is not None:
            slides.append(int(su["slide"]))
    page_meta = any(u.get("page_metadata_available") for u in units)
    slide_meta = any(u.get("slide_metadata_available") for u in units)
    return (
        units,
        min(pages) if pages else None,
        max(pages) if pages else None,
        min(slides) if slides else None,
        max(slides) if slides else None,
        page_meta,
        slide_meta,
    )


def build_cdp_topic_index(cdp_bundle: Dict[str, Any]) -> Dict[str, Any]:
    """Compact weekly theory/practical index for chunk-level mapping."""
    weekly = (cdp_bundle or {}).get("weekly") or {}

    def pack_rows(kind: str, rows: List[dict] | None) -> List[dict[str, Any]]:
        out: List[dict[str, Any]] = []
        for i, r in enumerate(rows or [], start=1):
            if not isinstance(r, dict):
                continue
            rid = f"{kind}-{i}"
            out.append(
                annotate_cdp_topic_row(
                    {
                        "row_id": rid,
                        "row_type": "theory" if kind == "theory" else "practical",
                        "week": str(r.get("week", "") or "").strip(),
                        "topic_title": str(r.get("topic", "") or "").strip(),
                        "clos_claimed": str(r.get("clos", "") or "").strip(),
                        "gas_claimed": str(r.get("gas", "") or "").strip(),
                        "teaching_methods": str(r.get("methods", "") or "").strip(),
                        "assessment_methods": str(r.get("assessment", "") or "").strip(),
                        "hours": str(r.get("hours", "") or "").strip(),
                    }
                )
            )
        return out

    theory = pack_rows("theory", weekly.get("theory_rows"))
    practical = pack_rows("practical", weekly.get("practical_rows"))
    return {
        "schema_version": CDP_TOPIC_INDEX_SCHEMA,
        "theory_rows": theory,
        "practical_rows": practical,
        "schedule_context_rows": schedule_context_rows(theory + practical),
    }


def build_coverage_chunk_index(
    *,
    theory_current: List[HandoutChunk],
    theory_previous: Optional[List[HandoutChunk]],
    lab_current: Optional[List[HandoutChunk]],
    lab_previous: Optional[List[HandoutChunk]],
) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Build ordered coverage chunks from extracted handout pages/slides.

    Returns (chunks, summary) where summary includes caps, limitations, excerpt_digest.
    """
    chunk_chars, overlap, max_per_file, max_per_job, _batch = _coverage_settings()
    limitations: List[str] = []
    all_chunks: List[Dict[str, Any]] = []
    total_before_cap = 0
    excluded_by_file_cap = 0
    excluded_by_job_cap = 0

    buckets: List[tuple[str, Optional[List[HandoutChunk]]]] = [
        ("THEORY_CURRENT", theory_current),
        ("THEORY_PREVIOUS", theory_previous),
        ("LAB_CURRENT", lab_current),
        ("LAB_PREVIOUS", lab_previous),
    ]

    for bucket, corp in buckets:
        if not corp:
            continue
        by_file: dict[str, List[HandoutChunk]] = defaultdict(list)
        for ch in corp:
            fn = str(ch.get("file") or "unknown")
            by_file[fn].append(ch)

        for fname in sorted(by_file.keys()):
            ordered = _ordered_chunks_for_file(by_file[fname])
            label = fname.split("/")[-1].split("\\")[-1]
            combined_parts: List[str] = []
            blocks: list[dict[str, Any]] = []
            cursor = 0
            for ch in ordered:
                unit = str(ch.get("unit") or "")
                head = (str(ch.get("heading") or "") or "").strip()[:120]
                body = (str(ch.get("text") or "") or "").strip()
                block = f"[{unit}] {head}\n{body}".strip()
                if not block:
                    continue
                start = cursor
                combined_parts.append(block)
                cursor += len(block) + 2
                blocks.append(
                    {
                        "start": start,
                        "end": start + len(block),
                        "source_unit": handout_chunk_to_source_unit(ch, file_label=label),
                    }
                )
            combined = "\n\n".join(combined_parts)
            split_ranges = _split_text_with_overlap_ranges(
                combined,
                chunk_chars=chunk_chars,
                overlap=overlap,
                max_chunks=max_per_file,
            )
            theoretical = _count_theoretical_splits(combined, chunk_chars, overlap)
            if theoretical > len(split_ranges):
                excluded_by_file_cap += theoretical - len(split_ranges)
            for local_i, (snippet, span_start, span_end) in enumerate(split_ranges):
                total_before_cap += 1
                cid = f"{bucket}|{fname}|{local_i}"
                units, p0, p1, s0, s1, page_meta, slide_meta = _span_source_metadata(
                    blocks, span_start, span_end
                )
                page_range = None
                if p0 is not None and p1 is not None and p0 != p1:
                    page_range = f"{p0}-{p1}"
                elif p0 is not None:
                    page_range = str(p0)
                source_label = ""
                if p0 is not None:
                    source_label = f"page {p0}" if p0 == p1 or p1 is None else f"pages {p0}-{p1}"
                elif s0 is not None:
                    source_label = f"slide {s0}" if s0 == s1 or s1 is None else f"slides {s0}-{s1}"
                all_chunks.append(
                    {
                        "chunk_id": cid,
                        "file": fname,
                        "chunk_index": local_i,
                        "bucket": bucket,
                        "source_type": bucket_to_source_type(bucket),
                        "file_label": label,
                        "char_count": len(snippet),
                        "text_snippet": snippet,
                        "source_units": units,
                        "page_start": p0,
                        "page_end": p1,
                        "slide_start": s0,
                        "slide_end": s1,
                        "page_range": page_range,
                        "page_metadata_available": page_meta,
                        "slide_metadata_available": slide_meta,
                        "source_label": source_label,
                    }
                )

    if len(all_chunks) > max_per_job:
        excluded_by_job_cap = len(all_chunks) - max_per_job
        all_chunks = all_chunks[:max_per_job]
        limitations.append(
            f"Job chunk cap reached ({max_per_job} chunks retained; {excluded_by_job_cap} additional "
            "ordered chunks were not sent to the chunk-map model. Review is not claimed to cover excluded material."
        )
    if excluded_by_file_cap > 0:
        limitations.append(
            f"Per-file chunk cap ({max_per_file}) applied on at least one file; "
            f"approximately {excluded_by_file_cap} extra window(s) were not mapped."
        )

    digest: List[dict[str, Any]] = []
    for ch in all_chunks[:24]:
        digest.append(
            {
                "chunk_id": ch["chunk_id"],
                "file": ch["file"],
                "file_label": ch.get("file_label"),
                "source_type": ch["source_type"],
                "source_label": ch.get("source_label"),
                "page_range": ch.get("page_range"),
                "page_start": ch.get("page_start"),
                "slide_start": ch.get("slide_start"),
                "page_metadata_available": ch.get("page_metadata_available"),
                "slide_metadata_available": ch.get("slide_metadata_available"),
                "preview": (ch.get("text_snippet") or "")[:320],
            }
        )

    summary = {
        "schema_version": "chunk_index_summary_v1",
        "total_chunks": len(all_chunks),
        "total_chunks_before_job_cap": total_before_cap,
        "total_chunks_excluded_by_job_cap": excluded_by_job_cap,
        "chunk_chars": chunk_chars,
        "overlap_chars": overlap,
        "max_chunks_per_file": max_per_file,
        "max_chunks_per_job": max_per_job,
        "chunk_batch_size": _batch,
        "excerpt_digest": digest,
        "limitations": limitations,
    }
    return all_chunks, summary


def _count_theoretical_splits(text: str, chunk_chars: int, overlap: int) -> int:
    """Rough count of windows if uncapped (for messaging only)."""
    t = (text or "").strip()
    if not t:
        return 0
    if len(t) <= chunk_chars:
        return 1
    step = max(1, chunk_chars - overlap)
    return 1 + (len(t) - chunk_chars + step - 1) // step


def _chunk_for_model_payload(c: dict[str, Any]) -> dict[str, Any]:
    return {
        "chunk_id": c["chunk_id"],
        "file": c["file"],
        "file_label": c.get("file_label"),
        "source_type": c["source_type"],
        "source_label": c.get("source_label"),
        "page_start": c.get("page_start"),
        "page_end": c.get("page_end"),
        "page_range": c.get("page_range"),
        "slide_start": c.get("slide_start"),
        "slide_end": c.get("slide_end"),
        "page_metadata_available": bool(c.get("page_metadata_available")),
        "slide_metadata_available": bool(c.get("slide_metadata_available")),
        "char_count": c["char_count"],
        "text_snippet": c["text_snippet"],
    }


def build_chunk_map_messages(
    *,
    cdp_topic_index: dict[str, Any],
    batch_chunks: List[Dict[str, Any]],
    batch_index: int,
) -> list[dict[str, str]]:
    system = (
        "You map UTAS Course Audit uploaded teaching materials to an approved CDP weekly plan. "
        "Output a single JSON object only.\n"
        "Strict rules:\n"
        "- Do NOT invent evidence. Only use chunk text and the CDP topic index supplied.\n"
        "- Map handout evidence ONLY to theory_rows and practical_rows (teaching-content weeks). "
        "schedule_context_rows (exams, tests, submissions, revision, holidays) are schedule context — "
        "do NOT treat them as missing handout topics or flag weak material alignment for them.\n"
        "- For EVERY matched_cdp_rows entry where match_strength is not none, you MUST include a "
        "non-empty evidence_references array with traceable sources.\n"
        "- Only include matched_cdp_rows for teaching-content row_ids from the topic index.\n"
        "- Use ONLY page/slide numbers present in chunk_batch metadata (page_start, page_range, slide_start, etc.).\n"
        "- If page_metadata_available is false, set page and page_range to null — do NOT invent page numbers.\n"
        "- Prefer exact file_label + page/slide/chunk_id; keep evidence_snippet short (under 200 chars).\n"
        "- Judge whether materials support approved CLOs and core course content; weekly rows are supporting context.\n"
        "- Note assessment_support (rubrics, practice questions, revision guidance) separately from CLO/topic coverage.\n"
        "- Provide concerns_for_pc_checklist and concerns_for_cc_checklist as short operational bullets "
        "(not final checklist verdicts).\n"
        "- Never mention pillars, KPIs, or measurement dashboards.\n"
        f'- schema_version must be "{CHUNK_MAP_SCHEMA}".'
    )
    payload = {
        "cdp_topic_index": cdp_topic_index,
        "chunk_batch": [_chunk_for_model_payload(c) for c in batch_chunks],
        "batch_index": batch_index,
        "evidence_reference_shape": EVIDENCE_REFERENCE_SHAPE,
        "required_json_shape": {
            "schema_version": CHUNK_MAP_SCHEMA,
            "reviewed_chunks": ["chunk_id strings"],
            "material_topics_detected": ["string"],
            "matched_cdp_rows": [
                {
                    "row_type": "theory|practical",
                    "row_id": "theory-1 or practical-2",
                    "week_label": "string",
                    "match_strength": "strong|partial|weak|none",
                    "evidence_summary": "string",
                    "missing_or_weak_evidence": "string",
                    "evidence_references": [EVIDENCE_REFERENCE_SHAPE],
                }
            ],
            "chunk_evidence": [
                {
                    "chunk_id": "string",
                    "evidence_references": [EVIDENCE_REFERENCE_SHAPE],
                }
            ],
            "practical_evidence_detected": "yes|partial|no",
            "assessment_evidence_detected": "yes|partial|no",
            "cdps_topics_not_found_in_this_batch": ["string"],
            "concerns_for_pc_checklist": ["string"],
            "concerns_for_cc_checklist": ["string"],
            "limitations": ["string"],
        },
    }
    user = (
        "Map this batch of material chunks to CDP weekly rows and checklist-relevant signals.\n\n"
        + json.dumps(payload, ensure_ascii=False)
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


_STRENGTH_RANK = {"strong": 3, "partial": 2, "weak": 1, "none": 0, "": 0}


def _finalize_row_sources(st: dict[str, Any]) -> None:
    """Build source_summary and weak_or_missing_sources from structured refs."""
    refs = list(st.get("evidence_sources") or [])
    if refs:
        st["source_summary"] = format_inline_material_citations(refs, max_refs=5)
        if st.get("evidence_found") in ("no", "partial"):
            gaps = st.get("gaps") or []
            missing = str(st.get("evidence_summary") or (gaps[0] if gaps else "")).strip()
            if missing or st.get("cited_chunks"):
                st["weak_or_missing_sources"] = [
                    x
                    for x in [
                        missing[:300] if missing else "",
                        "Searched chunks: " + ", ".join((st.get("cited_chunks") or [])[:6]),
                    ]
                    if x
                ]
    elif st.get("evidence_found") in ("no", "partial"):
        st["weak_or_missing_sources"] = [
            "No mapped source citations for this CDP row in reviewed chunks."
        ]


def reduce_chunk_maps_to_evidence_matrix(
    *,
    cdp_topic_index: dict[str, Any],
    chunk_map_outputs: List[dict[str, Any]],
    chunk_index_summary: dict[str, Any],
    coverage_chunks: List[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Deterministic aggregation of chunk-map batches into row-level evidence."""
    theory_all = list((cdp_topic_index or {}).get("theory_rows") or [])
    practical_all = list((cdp_topic_index or {}).get("practical_rows") or [])
    theory_rows = [r for r in theory_all if is_teaching_content_row(r)]
    practical_rows = [r for r in practical_all if is_teaching_content_row(r)]
    schedule_rows = schedule_context_rows(theory_all + practical_all)
    chunk_catalog = build_chunk_catalog(coverage_chunks)

    def init_row(r: dict) -> dict[str, Any]:
        rid = str(r.get("row_id") or "")
        return {
            "row_id": rid,
            "row_type": str(r.get("row_type") or ""),
            "week": str(r.get("week") or ""),
            "topic_title": str(r.get("topic_title") or ""),
            "evidence_found": "no",
            "best_material_sources": [],
            "evidence_sources": [],
            "cited_chunks": [],
            "source_summary": "",
            "weak_or_missing_sources": [],
            "matched_chunk_count": 0,
            "evidence_summary": "",
            "gaps": [],
        }

    def _append_refs(st: dict[str, Any], refs: list) -> None:
        for raw in refs or []:
            if not isinstance(raw, dict):
                continue
            nr = normalize_evidence_reference(raw, chunk_catalog=chunk_catalog)
            st["evidence_sources"] = _dedupe_evidence_references(
                list(st.get("evidence_sources") or []) + [nr]
            )
            cid = nr.get("chunk_id")
            if cid and cid not in st["cited_chunks"]:
                st["cited_chunks"].append(cid)

    theory_state = {str(r.get("row_id")): init_row(r) for r in theory_rows if r.get("row_id")}
    practical_state = {str(r.get("row_id")): init_row(r) for r in practical_rows if r.get("row_id")}
    row_max_rank: dict[str, int] = defaultdict(int)

    assessment_hits: List[str] = []
    assessment_misses: List[str] = []
    weak_or_missing: List[str] = []

    for batch in chunk_map_outputs:
        if not isinstance(batch, dict):
            continue
        for row in batch.get("matched_cdp_rows") or []:
            if not isinstance(row, dict):
                continue
            rid = str(row.get("row_id") or "").strip()
            rt = str(row.get("row_type") or "").strip().lower()
            strength = str(row.get("match_strength") or "none").strip().lower()
            rank = _STRENGTH_RANK.get(strength, 0)
            summary = str(row.get("evidence_summary") or "").strip()
            miss = str(row.get("missing_or_weak_evidence") or "").strip()
            store = theory_state if rt == "theory" else practical_state
            if rid not in store:
                continue
            st = store[rid]
            st["matched_chunk_count"] = int(st["matched_chunk_count"]) + 1
            row_max_rank[rid] = max(row_max_rank[rid], rank)
            if summary:
                if summary not in (st["evidence_summary"] or ""):
                    st["evidence_summary"] = (
                        (st["evidence_summary"] + " | " + summary).strip(" |") if st["evidence_summary"] else summary
                    )
            if miss:
                st["gaps"].append(miss)
            _append_refs(st, row.get("evidence_references") or [])

        for ce in batch.get("chunk_evidence") or []:
            if not isinstance(ce, dict):
                continue
            cid = str(ce.get("chunk_id") or "").strip()
            refs = ce.get("evidence_references") or []
            if not cid or not refs:
                continue
            for store in (theory_state, practical_state):
                for st in store.values():
                    if cid in (st.get("cited_chunks") or []):
                        _append_refs(st, refs)

        pe = str(batch.get("practical_evidence_detected") or "").lower()
        if pe in ("yes", "partial"):
            pass
        ae = str(batch.get("assessment_evidence_detected") or "").lower()
        if ae == "yes":
            assessment_hits.append("Batch indicates assessment evidence in materials.")
        elif ae == "partial":
            assessment_hits.append("Batch indicates partial assessment evidence.")
        elif ae == "no":
            assessment_misses.append("Batch did not find assessment evidence in these chunks.")

    def _rank_to_label(rk: int) -> str:
        if rk >= 3:
            return "yes"
        if rk >= 2:
            return "partial"
        if rk >= 1:
            return "partial"
        return "no"

    for rid, st in theory_state.items():
        rk = row_max_rank.get(rid, 0)
        st["evidence_found"] = _rank_to_label(rk)
        if st["evidence_found"] in ("no", "partial") and not (st.get("evidence_summary") or "").strip():
            weak_or_missing.append(
                f"Theory row {rid} ({st.get('week', '')}) {st.get('topic_title', '')}: material alignment weak or missing."
            )
        src = (st.get("evidence_summary") or "").strip()
        if src:
            st["best_material_sources"] = [src[:400]]
        _finalize_row_sources(st)

    for rid, st in practical_state.items():
        rk = row_max_rank.get(rid, 0)
        st["evidence_found"] = _rank_to_label(rk)
        st["hands_on_evidence_found"] = "yes" if rk >= 3 else ("partial" if rk >= 2 else ("partial" if rk == 1 else "no"))
        if st["evidence_found"] in ("no", "partial") and not (st.get("evidence_summary") or "").strip():
            weak_or_missing.append(
                f"Practical row {rid} ({st.get('week', '')}) {st.get('topic_title', '')}: "
                "lab/practical material evidence weak or missing."
            )
        src = (st.get("evidence_summary") or "").strip()
        if src:
            st["best_material_sources"] = [src[:400]]
        _finalize_row_sources(st)

    total_considered = int(chunk_index_summary.get("total_chunks") or 0)
    excluded = int(chunk_index_summary.get("total_chunks_excluded_by_job_cap") or 0)
    theory_with = sum(1 for s in theory_state.values() if s["evidence_found"] in ("yes", "partial"))
    prac_with = sum(1 for s in practical_state.values() if s["evidence_found"] in ("yes", "partial"))

    lims = list(chunk_index_summary.get("limitations") or [])
    for b in chunk_map_outputs:
        for x in b.get("limitations") or []:
            if isinstance(x, str) and x.strip():
                lims.append(x.strip())

    all_row_refs: list[dict[str, Any]] = []
    for st in list(theory_state.values()) + list(practical_state.values()):
        all_row_refs.extend(st.get("evidence_sources") or [])

    return {
        "schema_version": MATRIX_SCHEMA,
        "theory_rows": list(theory_state.values()),
        "practical_rows": list(practical_state.values()),
        "schedule_context_rows": [
            {
                "row_id": r.get("row_id"),
                "row_type": r.get("row_type"),
                "week": r.get("week"),
                "topic_title": r.get("topic_title"),
                "is_teaching_content": False,
            }
            for r in schedule_rows
        ],
        "citation_index": {
            "evidence_sources": _dedupe_evidence_references(all_row_refs)[:40],
            "sources_checked_line": format_inline_material_citations(all_row_refs, max_refs=8),
        },
        "assessment_support": {
            "evidence_in_materials": "; ".join(dict.fromkeys(assessment_hits)) if assessment_hits else "",
            "missing_assessment_support": "; ".join(dict.fromkeys(assessment_misses)) if assessment_misses else "",
        },
        "overall_material_coverage": {
            "total_chunks_considered": total_considered,
            "total_chunks_excluded_by_cap": excluded,
            "theory_rows_with_evidence": theory_with,
            "practical_rows_with_evidence": prac_with,
            "weak_or_missing_rows": weak_or_missing[:80],
        },
        "limitations": lims,
    }


def compact_context_for_stages(
    *,
    cdp_snapshot: dict[str, Any],
    chunk_index_summary: dict[str, Any],
    material_evidence_matrix: dict[str, Any],
) -> dict[str, Any]:
    """Small JSON-safe blob for later LLM stages (avoid huge raw uploads)."""
    cov = material_evidence_matrix.get("overall_material_coverage") or {}
    return {
        "cdp_snapshot_compact": {
            "course_code": cdp_snapshot.get("course_code"),
            "course_title": cdp_snapshot.get("course_title"),
            "semester": cdp_snapshot.get("semester"),
            "academic_year": cdp_snapshot.get("academic_year"),
            "weekly_topics": cdp_snapshot.get("weekly_topics"),
            "goals": (cdp_snapshot.get("goals") or "")[:4000],
            "clos": (cdp_snapshot.get("clos") or "")[:4000],
        },
        "chunk_index_summary": {
            "total_chunks": chunk_index_summary.get("total_chunks"),
            "limitations": chunk_index_summary.get("limitations"),
            "excerpt_digest": chunk_index_summary.get("excerpt_digest"),
        },
        "coverage_semantics": {
            "coverage_vs_outcomes": (
                "Judge whether uploaded materials cover approved CLOs and core course content. "
                "Use teaching-content weekly rows only as supporting context. "
                "Do not penalize materials for missing handouts on exam/test/submission weeks."
            ),
            "logical_sequence": (
                "Judge sequencing of actual teaching topics; ignore exam/submission schedule rows "
                "except as natural breaks."
            ),
            "assessment_alignment": (
                "Discuss tests, midterms, assignments, and finals only for assessment preparation "
                "guidance, rubrics, practice questions, or CLO linkage — not missing lecture handouts."
            ),
        },
        "material_evidence_matrix": {
            "theory_rows": (material_evidence_matrix.get("theory_rows") or [])[:40],
            "practical_rows": (material_evidence_matrix.get("practical_rows") or [])[:40],
            "schedule_context_rows": (material_evidence_matrix.get("schedule_context_rows") or [])[:40],
            "assessment_support": material_evidence_matrix.get("assessment_support"),
            "overall_material_coverage": cov,
            "limitations": (material_evidence_matrix.get("limitations") or [])[:30],
            "citation_index": material_evidence_matrix.get("citation_index"),
        },
    }
