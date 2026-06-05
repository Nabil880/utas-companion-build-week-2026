"""
Celery tasks for Observatory analysis runs (Phase 2C.1 / 2D.2).

Sequential pipeline using **OpenAI only** (no stub execution path, no OpenRouter).

Optional ``provider`` keyword arguments on tasks are **ignored** (backwards compatibility
for older callers); execution always uses ``analysis_ai`` → ``ai_client``.

**Entrypoints:**

- ``run_observatory_analysis_pipeline(run_id)`` — full run: pillars then synthesis.

- ``run_observatory_pillar_analysis(run_id, pillar_key)`` — single pillar row.

- ``run_observatory_synthesis(run_id)`` — synthesis only. Do not use it to “finish” a run
  that is already ``COMPLETED``; it returns immediately without another
  ``OBSERVATORY_SCAN_COMPLETED`` (guarded + idempotent audit helper).
"""

from __future__ import annotations

import traceback
from typing import Any

from celery import shared_task
from django.utils import timezone

from apps.observatory.models import (
    ObservatoryAnalysisRun,
    ObservatoryPillarAnalysis,
    ObservatorySynthesis,
)
from apps.observatory.services.analysis_ai import run_pillar_ai_analysis, run_synthesis_ai_analysis
from apps.observatory.services.ai_client import ObservatoryAIConfigError, ObservatoryAIError
from apps.workflows.models import AuditLog


def _audit(actor, action: str, entity_type: str, entity_id: str, after: dict[str, Any] | None = None) -> None:
    AuditLog.objects.create(
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        after=after or {},
    )


def _audit_scan_completed_once(
    actor,
    run_id: int,
    *,
    after: dict[str, Any] | None = None,
) -> None:
    """
    Log OBSERVATORY_SCAN_COMPLETED at most once per ObservatoryAnalysisRun (no DB uniqueness).

    Prevents duplicate completion noise if callers combine pipeline + synthesis tasks
    or retry after success.
    """
    eid = str(run_id)
    if AuditLog.objects.filter(
        action="OBSERVATORY_SCAN_COMPLETED",
        entity_type="ObservatoryAnalysisRun",
        entity_id=eid,
    ).exists():
        return
    payload = after if after is not None else {"synthesis": "completed"}
    _audit(actor, "OBSERVATORY_SCAN_COMPLETED", "ObservatoryAnalysisRun", eid, after=payload)


def _fail_run(
    run: ObservatoryAnalysisRun,
    message: str,
    *,
    mark_completed_timestamp: bool = True,
    failed_step: str = "pipeline",
) -> None:
    run.status = ObservatoryAnalysisRun.Status.FAILED
    run.overall_error = (message or "")[:4000]
    if mark_completed_timestamp:
        run.completed_at = timezone.now()
    fields = ["status", "overall_error", "updated_at"]
    if mark_completed_timestamp:
        fields.append("completed_at")
    run.save(update_fields=fields)
    _audit(
        run.created_by,
        "OBSERVATORY_SCAN_FAILED",
        "ObservatoryAnalysisRun",
        str(run.pk),
        after={"error": run.overall_error[:500], "failed_step": failed_step},
    )


def _execute_one_pillar(
    run: ObservatoryAnalysisRun,
    pa: ObservatoryPillarAnalysis,
    actor,
) -> bool:
    """Return False on failure (pillar row updated)."""
    if pa.status == ObservatoryPillarAnalysis.Status.COMPLETED:
        return True

    now = timezone.now()
    pa.status = ObservatoryPillarAnalysis.Status.RUNNING
    if not pa.started_at:
        pa.started_at = now
    pa.save(update_fields=["status", "started_at", "updated_at"])

    try:
        out, h, model_used, rmeta = run_pillar_ai_analysis(run, pa.pillar_key)
    except (ObservatoryAIConfigError, ObservatoryAIError) as exc:
        pa.status = ObservatoryPillarAnalysis.Status.FAILED
        pa.error_message = str(exc)[:4000]
        pa.completed_at = timezone.now()
        pa.save(update_fields=["status", "error_message", "completed_at", "updated_at"])
        return False
    except Exception as exc:  # noqa: BLE001
        pa.status = ObservatoryPillarAnalysis.Status.FAILED
        pa.error_message = f"{type(exc).__name__}: {exc}"[:4000]
        pa.completed_at = timezone.now()
        pa.save(update_fields=["status", "error_message", "completed_at", "updated_at"])
        return False

    pa.output_json = out
    pa.model_used = model_used
    pa.input_hash = h
    pa.raw_response_meta = rmeta
    pa.error_message = ""
    pa.status = ObservatoryPillarAnalysis.Status.COMPLETED
    pa.completed_at = timezone.now()
    pa.save(
        update_fields=[
            "output_json",
            "model_used",
            "input_hash",
            "raw_response_meta",
            "error_message",
            "status",
            "completed_at",
            "updated_at",
        ]
    )
    _audit(
        actor,
        "OBSERVATORY_PILLAR_ANALYSIS_COMPLETED",
        "ObservatoryPillarAnalysis",
        str(pa.pk),
        after={
            "pillar_key": pa.pillar_key,
            "run_id": run.pk,
            "input_hash": h,
            "model_used": model_used,
        },
    )
    return True


def _execute_synthesis_core(
    run: ObservatoryAnalysisRun,
    actor,
) -> tuple[bool, str]:
    """
    Return (success, model_used_for_audit).

    ``model_used_for_audit`` is set when synthesis completes; empty string on failure.
    """
    syn = getattr(run, "synthesis", None)
    if syn is None:
        return False, ""
    if syn.status == ObservatorySynthesis.Status.COMPLETED:
        return True, syn.model_used or ""

    now = timezone.now()
    syn.status = ObservatorySynthesis.Status.RUNNING
    if not syn.started_at:
        syn.started_at = now
    syn.save(update_fields=["status", "started_at", "updated_at"])

    try:
        out, h, model_used, rmeta = run_synthesis_ai_analysis(run)
    except (ObservatoryAIConfigError, ObservatoryAIError) as exc:
        syn.status = ObservatorySynthesis.Status.FAILED
        syn.error_message = str(exc)[:4000]
        syn.completed_at = timezone.now()
        syn.save(update_fields=["status", "error_message", "completed_at", "updated_at"])
        return False, ""
    except Exception as exc:  # noqa: BLE001
        syn.status = ObservatorySynthesis.Status.FAILED
        syn.error_message = f"{type(exc).__name__}: {exc}"[:4000]
        syn.completed_at = timezone.now()
        syn.save(update_fields=["status", "error_message", "completed_at", "updated_at"])
        return False, ""

    syn.output_json = out
    syn.model_used = model_used
    syn.input_hash = h
    syn.raw_response_meta = rmeta
    syn.error_message = ""
    syn.status = ObservatorySynthesis.Status.COMPLETED
    syn.completed_at = timezone.now()
    syn.save(
        update_fields=[
            "output_json",
            "model_used",
            "input_hash",
            "raw_response_meta",
            "error_message",
            "status",
            "completed_at",
            "updated_at",
        ]
    )
    _audit(
        actor,
        "OBSERVATORY_SYNTHESIS_COMPLETED",
        "ObservatorySynthesis",
        str(syn.pk),
        after={"run_id": run.pk, "input_hash": h, "model_used": model_used},
    )
    return True, model_used


@shared_task
def run_observatory_pillar_analysis(run_id: int, pillar_key: str, provider: str | None = None) -> None:
    """
    Unit task: process one pillar row via OpenAI (``provider`` is ignored).

    For a full scan prefer ``run_observatory_analysis_pipeline``.
    """
    _ = provider
    try:
        run = ObservatoryAnalysisRun.objects.select_related("snapshot", "created_by").get(pk=run_id)
    except ObservatoryAnalysisRun.DoesNotExist:
        return

    if run.status in (
        ObservatoryAnalysisRun.Status.COMPLETED,
        ObservatoryAnalysisRun.Status.FAILED,
    ):
        return

    try:
        pa = ObservatoryPillarAnalysis.objects.get(run_id=run_id, pillar_key=pillar_key)
    except ObservatoryPillarAnalysis.DoesNotExist:
        return

    actor = run.created_by
    ok = _execute_one_pillar(run, pa, actor)
    if not ok:
        _fail_run(run, f"Pillar analysis failed for {pillar_key}.", mark_completed_timestamp=True)


@shared_task
def run_observatory_synthesis(run_id: int, provider: str | None = None) -> None:
    """
    Synthesis step only via OpenAI (``provider`` is ignored).

    If the run is already COMPLETED (or FAILED / PARTIAL), returns immediately without
    duplicate ``OBSERVATORY_SCAN_COMPLETED`` audit rows.
    """
    _ = provider
    try:
        run = ObservatoryAnalysisRun.objects.select_related("snapshot", "created_by", "synthesis").get(pk=run_id)
    except ObservatoryAnalysisRun.DoesNotExist:
        return

    if run.status in (
        ObservatoryAnalysisRun.Status.COMPLETED,
        ObservatoryAnalysisRun.Status.FAILED,
        ObservatoryAnalysisRun.Status.PARTIAL,
    ):
        return

    if run.pillar_analyses.exclude(status=ObservatoryPillarAnalysis.Status.COMPLETED).exists():
        syn = getattr(run, "synthesis", None)
        if syn and syn.status != ObservatorySynthesis.Status.COMPLETED:
            syn.status = ObservatorySynthesis.Status.FAILED
            syn.error_message = "Synthesis prerequisites not met (pillars not all completed)."
            syn.completed_at = timezone.now()
            syn.save(update_fields=["status", "error_message", "completed_at", "updated_at"])
        run.status = ObservatoryAnalysisRun.Status.FAILED
        run.overall_error = "Synthesis invoked before all pillar analyses completed."
        run.completed_at = timezone.now()
        run.save(update_fields=["status", "overall_error", "completed_at", "updated_at"])
        _audit(
            run.created_by,
            "OBSERVATORY_SCAN_FAILED",
            "ObservatoryAnalysisRun",
            str(run.pk),
            after={"error": run.overall_error[:500], "failed_step": "synthesis_prereq"},
        )
        return

    actor = run.created_by
    run.status = ObservatoryAnalysisRun.Status.SYNTHESIS_RUNNING
    run.save(update_fields=["status", "updated_at"])
    ok, comp_model = _execute_synthesis_core(run, actor)
    if ok:
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = timezone.now()
        run.overall_error = ""
        run.save(update_fields=["status", "completed_at", "overall_error", "updated_at"])
        _audit_scan_completed_once(
            actor,
            run.pk,
            after={"synthesis": "completed", "model_used": comp_model},
        )
    else:
        run.status = ObservatoryAnalysisRun.Status.PARTIAL
        run.overall_error = "Synthesis step failed; completed pillar outputs may still be usable."
        run.completed_at = timezone.now()
        run.save(update_fields=["status", "overall_error", "completed_at", "updated_at"])
        _audit(
            actor,
            "OBSERVATORY_SCAN_FAILED",
            "ObservatoryAnalysisRun",
            str(run.pk),
            after={"error": run.overall_error[:500], "failed_step": "synthesis"},
        )


@shared_task
def run_observatory_analysis_pipeline(run_id: int, provider: str | None = None) -> None:
    """
    **Preferred** full-run entrypoint: sequential pillars then synthesis via OpenAI.

    ``provider`` is ignored (legacy keyword).

    Accepts runs in SNAPSHOT_READY or PENDING only. Terminal runs are no-ops.
    """
    _ = provider
    try:
        run = ObservatoryAnalysisRun.objects.select_related("snapshot", "created_by", "synthesis").get(pk=run_id)
    except ObservatoryAnalysisRun.DoesNotExist:
        return

    if run.status in (
        ObservatoryAnalysisRun.Status.COMPLETED,
        ObservatoryAnalysisRun.Status.FAILED,
        ObservatoryAnalysisRun.Status.PARTIAL,
    ):
        return

    if run.status not in (
        ObservatoryAnalysisRun.Status.SNAPSHOT_READY,
        ObservatoryAnalysisRun.Status.PENDING,
    ):
        return

    actor = run.created_by

    try:
        run.status = ObservatoryAnalysisRun.Status.PILLARS_RUNNING
        run.save(update_fields=["status", "updated_at"])

        for pa in run.pillar_analyses.order_by("pillar_key"):
            ok = _execute_one_pillar(run, pa, actor)
            if not ok:
                _fail_run(
                    run,
                    f"Pillar analysis failed for {pa.pillar_key}.",
                    mark_completed_timestamp=True,
                )
                return

        run.status = ObservatoryAnalysisRun.Status.SYNTHESIS_RUNNING
        run.save(update_fields=["status", "updated_at"])

        ok_syn, comp_model = _execute_synthesis_core(run, actor)
        if ok_syn:
            run.status = ObservatoryAnalysisRun.Status.COMPLETED
            run.completed_at = timezone.now()
            run.overall_error = ""
            run.save(update_fields=["status", "completed_at", "overall_error", "updated_at"])
            _audit_scan_completed_once(
                actor,
                run.pk,
                after={"synthesis": "completed", "model_used": comp_model},
            )
        else:
            run.status = ObservatoryAnalysisRun.Status.PARTIAL
            run.overall_error = "Synthesis step failed; completed pillar outputs may still be usable."
            run.completed_at = timezone.now()
            run.save(update_fields=["status", "overall_error", "completed_at", "updated_at"])
            _audit(
                actor,
                "OBSERVATORY_SCAN_FAILED",
                "ObservatoryAnalysisRun",
                str(run.pk),
                after={"error": run.overall_error[:500], "failed_step": "synthesis"},
            )
    except Exception as exc:  # noqa: BLE001 — never leave run without a recorded failure
        tb = traceback.format_exc()
        _fail_run(run, f"Pipeline error: {type(exc).__name__}: {exc}\n{tb}"[:4000], mark_completed_timestamp=True)
