"""
Course Audit AI v2 — staged OpenAI pipeline (CA-AI-2B + CA-AI-2C coverage engine).

Runs in the Celery worker via ``execute_course_audit_ai_pipeline`` in services.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional, Tuple

from django.conf import settings

from apps.platform_ai.client import admin_diagnostic_payload, call_openai_chat_json, raise_schema_error
from apps.platform_ai.errors import PlatformAIError

from .ai_final_review import (
    FINAL_REVIEW_SCHEMA,
    build_final_review_messages,
    build_selected_source_excerpts,
    inventory_has_previous_materials,
    validate_and_normalize_final_review,
)
from .ai_material_coverage import (
    build_cdp_topic_index,
    build_chunk_catalog,
    build_chunk_map_messages,
    build_coverage_chunk_index,
    compact_context_for_stages,
    normalize_chunk_map_batch_output,
    reduce_chunk_maps_to_evidence_matrix,
)
from .audit_pipeline import HandoutChunk, build_course_audit_ai_material_pack
from .cdp_bundle import build_llm_cdp_bundle
from .cdp_row_classification import chunk_map_topic_index
from .models import CourseAuditRequest

JsonCall = Callable[..., tuple[dict[str, Any], str]]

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

# Larger caps than legacy single-call OpenRouter path (faithful handling of big bundles).
_V2_CAP_CURRENT = 140
_V2_CAP_PREVIOUS = 100
_V2_COMPACT_CHARS = 3200


class CourseAuditAIPipelineError(Exception):
    """Wraps ``PlatformAIError`` with a stable stage label for diagnostics."""

    def __init__(self, stage: str, cause: PlatformAIError) -> None:
        self.stage = stage
        self.cause = cause
        super().__init__(cause.user_message)


def _course_audit_model_timeout() -> tuple[str, int]:
    model = (getattr(settings, "COURSE_AUDIT_AI_MODEL", None) or "").strip() or "gpt-4o-mini"
    timeout = int(getattr(settings, "COURSE_AUDIT_AI_TIMEOUT", 180))
    return model, timeout


def _invoke_llm(
    messages: list[dict[str, str]],
    *,
    purpose: str,
    correlation_id: str,
    call_json: JsonCall | None,
) -> tuple[dict[str, Any], str]:
    fn = call_json or call_openai_chat_json
    model, timeout = _course_audit_model_timeout()
    return fn(
        messages,
        purpose=purpose,
        correlation_id=correlation_id or None,
        model=model,
        timeout=timeout,
    )


def _stage(platform_stage: str, fn):
    try:
        return fn()
    except PlatformAIError as exc:
        raise CourseAuditAIPipelineError(platform_stage, exc) from exc


def build_material_inventory_v1(
    *,
    theory_current: List[HandoutChunk],
    theory_previous: Optional[List[HandoutChunk]],
    lab_current: Optional[List[HandoutChunk]],
    lab_previous: Optional[List[HandoutChunk]],
) -> dict[str, Any]:
    files_out: list[dict[str, Any]] = []
    limitations: list[str] = []

    def ingest(bucket: str, corp: Optional[List[HandoutChunk]]) -> None:
        nonlocal files_out
        if not corp:
            return
        by_file: dict[str, list[HandoutChunk]] = {}
        for ch in corp:
            fn = str(ch.get("file") or "unknown")
            by_file.setdefault(fn, []).append(ch)
        for fname, chunks in sorted(by_file.items()):
            pages = len(chunks)
            nonempty = sum(1 for c in chunks if (str(c.get("text") or "").strip()))
            empty = pages - nonempty
            chars = sum(len(str(c.get("text") or "")) for c in chunks)
            empty_fraction = (empty / pages) if pages else 0.0
            warns: list[str] = []
            low = str(fname).lower()
            if low.endswith(".ppt"):
                warns.append("Legacy .ppt format — text extraction may be unavailable.")
            if empty_fraction >= 0.5:
                warns.append("Many pages/slides have little or no extractable text (possible scan/image PDF).")
            head = " ".join(str(c.get("heading") or "") for c in chunks[:3]).lower()
            if "unsupported" in head:
                warns.append("Unsupported or stub extraction for this file type.")

            files_out.append(
                {
                    "name": fname,
                    "bucket": bucket,
                    "pages_or_slides": pages,
                    "extractable_text_chars": chars,
                    "empty_fraction": round(empty_fraction, 4),
                    "empty_count": empty,
                    "warnings": warns,
                }
            )

    ingest("THEORY_CURRENT", theory_current)
    ingest("THEORY_PREVIOUS", theory_previous)
    ingest("LAB_CURRENT", lab_current)
    ingest("LAB_PREVIOUS", lab_previous)

    lc = len(theory_current or [])
    lp = len(theory_previous or [])
    labc = len(lab_current or [])
    labp = len(lab_previous or [])
    total_chunks = lc + lp + labc + labp
    total_chars = 0
    for corp in (theory_current, theory_previous, lab_current, lab_previous):
        if not corp:
            continue
        for c in corp:
            total_chars += len(str(c.get("text") or ""))

    if total_chunks > _V2_CAP_CURRENT * 4:
        limitations.append(
            "Large upload bundle — prompts include a capped subset of pages/slides (head/tail sampling)."
        )

    return {
        "schema_version": "material_inventory_v1",
        "files": files_out,
        "corpus_stats": {
            "total_chunks": total_chunks,
            "lecture_current_chunks": lc,
            "lecture_previous_chunks": lp,
            "lab_current_chunks": labc,
            "lab_previous_chunks": labp,
            "total_extractable_chars": total_chars,
            "limitations": limitations,
        },
    }


def _stage1_messages(cdp_snapshot: dict, inventory: dict, stage_context: dict) -> list[dict[str, str]]:
    system = (
        "You support UTAS Course Audit preparation. Output a single JSON object only.\n"
        "Rules:\n"
        "- Use the material evidence matrix and chunk digest as primary material signals; "
        "they were derived from uploaded handouts — do not contradict them with invented detail.\n"
        "- Treat the CDP snapshot as context about intended delivery — do not invent syllabus facts.\n"
        "- Be conservative where the matrix shows weak or missing row evidence.\n"
        "- Clearly distinguish lecture/theory vs lab/practical signals when both appear.\n"
        "- Distinguish current vs previous materials when the inventory shows previous uploads.\n"
        "- Do NOT produce final PC/CC checklist verdicts here.\n"
        "- Avoid institutional strategy framing—stay operational.\n"
        "- Never mention pillars, KPIs, or measurement dashboards.\n"
        '- Schema version must be \"course_audit_material_overview_v1\".'
    )
    user_payload = {
        "material_inventory_v1": inventory,
        "cdp_snapshot": cdp_snapshot,
        "coverage_engine_context": stage_context,
        "required_json_shape": {
            "schema_version": "course_audit_material_overview_v1",
            "topic_sketch": ["string"],
            "week_guesses": [{"week_hint": "string", "notes": "string"}],
            "coverage_notes": ["string"],
            "limitations": ["string"],
            "confidence": "low|medium|high",
        },
    }
    user = (
        "Summarize what the uploaded materials appear to cover, grounded in the coverage engine output.\n\n"
        + json.dumps(user_payload, ensure_ascii=False)
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _stage2_messages(
    cdp_snapshot: dict,
    inventory: dict,
    overview: dict,
    stage_context: dict,
) -> list[dict[str, str]]:
    system = (
        "You align UTAS Course Audit teaching materials with an approved CDP plan. Output JSON only.\n"
        "- Use the material_evidence_matrix as the primary row-level evidence summary; "
        "supplement with coverage context — do not invent unseen handout content.\n"
        "- Align teaching-content theory and practical rows only; schedule_context_rows "
        "(exams, tests, submissions) are not missing handout topics.\n"
        "- CLO / GA alignment must reflect whether materials support approved outcomes and core content.\n"
        "- Assessment schedule rows may note missing rubrics/practice/revision guidance, not missing lecture slides.\n"
        "- Be conservative — insufficient matrix evidence means weak/partial alignment, not strong.\n"
        "- Avoid pillars/KPI/strategic-dashboard wording.\n"
        '- schema_version must be \"course_audit_cdp_alignment_v1\".'
    )
    user_payload = {
        "cdp_snapshot": cdp_snapshot,
        "material_inventory_v1": inventory,
        "course_audit_material_overview_v1": overview,
        "coverage_engine_context": stage_context,
        "required_json_shape": {
            "schema_version": "course_audit_cdp_alignment_v1",
            "theory_rows": [
                {
                    "week_ref": "string",
                    "cdp_topic": "string",
                    "alignment": "strong|partial|missing|not_applicable",
                    "evidence_strength": "strong|partial|insufficient",
                    "notes": "string",
                    "refs": [{"file": "string", "unit": "string", "note": "string"}],
                }
            ],
            "practical_rows": "same shape as theory_rows",
            "clo_ga_alignment": [
                {
                    "label": "string",
                    "alignment": "strong|partial|missing|not_applicable",
                    "evidence_strength": "strong|partial|insufficient",
                    "notes": "string",
                    "refs": [],
                }
            ],
            "missing_or_weak_evidence": ["string"],
            "refs": [{"file": "string", "unit": "string", "note": "string"}],
        },
    }
    user = (
        "Compare CDP weekly theory/practical coverage with the evidence matrix and context.\n\n"
        + json.dumps(user_payload, ensure_ascii=False)
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _validate_schema_version(data: dict, expected: str, *, correlation_id: str, model: str | None) -> None:
    got = str((data or {}).get("schema_version") or "").strip()
    if got != expected:
        raise_schema_error(
            message=f"Expected schema_version={expected!r}, got {got!r}.",
            correlation_id=correlation_id,
            model=model,
        )


def merge_course_audit_v2_outputs_to_legacy_result(stage_outputs: dict[str, Any]) -> dict[str, Any]:
    """
    Map ``course_audit_final_review_v2`` to legacy ``audit_result_json`` (sanitize/validate only).
    """
    inventory = stage_outputs.get("material_inventory") or stage_outputs.get("material_inventory_v1") or {}
    has_previous = inventory_has_previous_materials(inventory)
    final_raw = stage_outputs.get("course_audit_final_review_v2") or {}
    final = validate_and_normalize_final_review(final_raw, has_previous_materials=has_previous)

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


def execute_course_audit_ai_v2_pipeline(
    request: CourseAuditRequest,
    user,
    *,
    correlation_id: str,
    call_json: JsonCall | None = None,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """
    Run stages including CA-AI-2C chunk map/reduce, internal overview/alignment, then final reviewer (CA-AI-2G).

    Returns (legacy_result, pipeline_outputs_bundle, model_used).
    """
    del user  # attribution handled when saving CourseAuditRequest
    from apps.course_audit.services import load_upload_corpora  # noqa: WPS433 — avoid import cycle

    doc = request.cdp_document
    if not doc:
        raise ValueError("Course audit request has no linked CDP document.")

    bundle = build_llm_cdp_bundle(doc)
    theory_current, theory_previous, lab_current, lab_previous = load_upload_corpora(request)

    inventory = build_material_inventory_v1(
        theory_current=theory_current,
        theory_previous=theory_previous,
        lab_current=lab_current,
        lab_previous=lab_previous,
    )

    cdp_topic_index = build_cdp_topic_index(bundle)
    coverage_chunks, chunk_index_summary = build_coverage_chunk_index(
        theory_current=theory_current,
        theory_previous=theory_previous,
        lab_current=lab_current,
        lab_previous=lab_previous,
    )
    chunk_catalog = build_chunk_catalog(coverage_chunks)

    from apps.course_audit.ai_material_coverage import _coverage_settings as _cov  # noqa: PLC0415

    batch_size = _cov()[4]

    cid = correlation_id or ""
    model_used = ""
    chunk_map_outputs: list[dict[str, Any]] = []

    for bi in range(0, len(coverage_chunks), batch_size):
        batch = coverage_chunks[bi : bi + batch_size]
        if not batch:
            continue
        batch_idx = bi // batch_size

        def run_map(b=batch, idx=batch_idx):
            nonlocal model_used
            raw, mu = _invoke_llm(
                build_chunk_map_messages(
                    cdp_topic_index=chunk_map_topic_index(cdp_topic_index),
                    batch_chunks=b,
                    batch_index=idx,
                ),
                purpose=f"course_audit_ai_stage_chunk_map_batch_{idx}",
                correlation_id=cid,
                call_json=call_json,
            )
            model_used = mu or model_used
            _validate_schema_version(
                raw,
                "course_audit_chunk_evidence_map_v1",
                correlation_id=cid,
                model=mu,
            )
            return normalize_chunk_map_batch_output(raw, chunk_catalog=chunk_catalog)

        chunk_map_outputs.append(_stage(f"stage_chunk_map_batch_{batch_idx}", run_map))

    material_evidence_matrix = reduce_chunk_maps_to_evidence_matrix(
        cdp_topic_index=cdp_topic_index,
        chunk_map_outputs=chunk_map_outputs,
        chunk_index_summary=chunk_index_summary,
        coverage_chunks=coverage_chunks,
    )

    cdp_snapshot, _sections = build_course_audit_ai_material_pack(
        bundle,
        theory_current,
        theory_previous,
        lab_current,
        lab_previous,
        cap_current=_V2_CAP_CURRENT,
        cap_previous=_V2_CAP_PREVIOUS,
        compact_max_chars=_V2_COMPACT_CHARS,
    )

    stage_context = compact_context_for_stages(
        cdp_snapshot=cdp_snapshot,
        chunk_index_summary=chunk_index_summary,
        material_evidence_matrix=material_evidence_matrix,
    )

    def run_s1():
        nonlocal model_used
        raw, mu = _invoke_llm(
            _stage1_messages(cdp_snapshot, inventory, stage_context),
            purpose="course_audit_ai_stage_1_material_overview",
            correlation_id=cid,
            call_json=call_json,
        )
        model_used = mu or model_used
        _validate_schema_version(raw, "course_audit_material_overview_v1", correlation_id=cid, model=mu)
        return raw

    overview = _stage("stage_1_material_overview", run_s1)

    def run_s2():
        nonlocal model_used
        raw, mu = _invoke_llm(
            _stage2_messages(cdp_snapshot, inventory, overview, stage_context),
            purpose="course_audit_ai_stage_2_cdp_alignment",
            correlation_id=cid,
            call_json=call_json,
        )
        model_used = mu or model_used
        _validate_schema_version(raw, "course_audit_cdp_alignment_v1", correlation_id=cid, model=mu)
        return raw

    alignment = _stage("stage_2_cdp_alignment", run_s2)

    has_previous = inventory_has_previous_materials(inventory)
    source_excerpts = build_selected_source_excerpts(
        coverage_chunks,
        material_evidence_matrix,
    )

    def run_final():
        nonlocal model_used
        raw, mu = _invoke_llm(
            build_final_review_messages(
                cdp_snapshot=cdp_snapshot,
                cdp_topic_index=cdp_topic_index,
                inventory=inventory,
                stage_context=stage_context,
                overview=overview,
                alignment=alignment,
                source_excerpts=source_excerpts,
                material_evidence_matrix=material_evidence_matrix,
                has_previous_materials=has_previous,
            ),
            purpose="course_audit_ai_stage_final_review",
            correlation_id=cid,
            call_json=call_json,
        )
        model_used = mu or model_used
        _validate_schema_version(raw, FINAL_REVIEW_SCHEMA, correlation_id=cid, model=mu)
        return validate_and_normalize_final_review(raw, has_previous_materials=has_previous)

    final_review = _stage("stage_final_review", run_final)

    lim_merge: list[str] = []
    for src in (
        (inventory.get("corpus_stats") or {}).get("limitations"),
        chunk_index_summary.get("limitations"),
        material_evidence_matrix.get("limitations"),
    ):
        if isinstance(src, list):
            lim_merge.extend(str(x) for x in src if str(x).strip())

    pipeline_outputs: dict[str, Any] = {
        "model_used": model_used,
        "limitations": list(dict.fromkeys(lim_merge)),
        "material_inventory": inventory,
        "cdp_topic_index": cdp_topic_index,
        "chunk_index_summary": chunk_index_summary,
        "chunk_map_outputs": chunk_map_outputs,
        "material_evidence_matrix": material_evidence_matrix,
        "stage_context_compact": stage_context,
        "material_inventory_v1": inventory,
        "course_audit_material_overview_v1": overview,
        "course_audit_cdp_alignment_v1": alignment,
        "course_audit_final_review_v2": final_review,
        "selected_source_excerpts": source_excerpts,
    }

    legacy = merge_course_audit_v2_outputs_to_legacy_result(pipeline_outputs)
    return legacy, pipeline_outputs, model_used


def pipeline_failure_admin_diagnostic(
    err: CourseAuditAIPipelineError | PlatformAIError,
    *,
    job_correlation_id: str = "",
) -> dict[str, Any]:
    """Structured admin payload (safe for ``CourseAuditAIJob.admin_diagnostic_json``)."""
    if isinstance(err, CourseAuditAIPipelineError):
        base = admin_diagnostic_payload(
            err.cause,
            extra={"course_audit_ai_stage": err.stage, "job_correlation_id": job_correlation_id},
        )
        return base
    return admin_diagnostic_payload(err, extra={"job_correlation_id": job_correlation_id})
